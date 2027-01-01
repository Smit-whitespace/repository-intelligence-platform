"""Turn the staged diff into masked, labelled parts for a language model.

The model sees only the staged change with 12 unchanged lines around each
change, read from the index. Secret-like files are never requested from
git (see ``app.review.git``), and every credential-shaped value or value
of a secret-like name is masked before a line is stored anywhere.
"""

import hashlib
from collections.abc import Sequence
from dataclasses import dataclass, field, replace
from math import ceil
from pathlib import Path, PurePosixPath

from app.core.security.secret_files import is_secret_like_name
from app.core.storage.locations import is_protected_path
from app.core.tokens import count_tokens
from app.review.diff import DiffLine, FileDiff, Hunk, parse_diff
from app.review.git import StagedPath, is_secret_staged, list_staged, repo_root, staged_diff
from app.review.opinion.masking import mask_hunk, mask_path
from app.review.opinion.models import (
    Change,
    ChangeExcerpt,
    ChangePart,
    LeftOut,
    LeftOutReason,
)
from app.review.paths import classify_path, is_generated_path
from app.review.report import displayed

CONTEXT_LINES = 12
MAX_EXCERPT_LINES = 12
MAX_PART_TOKENS = 3500
MAX_PARTS = 8
_LONG_LINE = 1000
_KEPT_OF_LONG_LINE = 200
_CUT_NOTE = " … (line cut)"
PROSE_SUFFIXES = frozenset({".md", ".mdx", ".rst", ".txt", ".adoc"})
_LOCK_NAMES = frozenset(
    {"package-lock.json", "npm-shrinkwrap.json", "pnpm-lock.yaml", "go.sum"}
)
_MARKS = {"added": "+", "removed": "-", "context": " "}


def read_staged_change(repo: Path) -> Change:
    """The staged change of ``repo`` as parts, read from the index only."""

    files, left_out = _gather(repo)
    return build_change(files, left_out)


def build_change(
    files: list[FileDiff], left_out: Sequence[LeftOut] = ()
) -> Change:
    """Mask, label and pack ``files`` into parts. Pure: no git."""

    skipped = list(left_out)
    reviewed: list[FileDiff] = []
    for file in files:
        reason = _skip_reason(file)
        if reason is None:
            reviewed.append(file)
        else:
            skipped.append(LeftOut(path=file.path, reason=reason))
    reviewed.sort(key=lambda file: classify_path(file.path).is_test)

    masked = {file.path: _mask_file(file) for file in reviewed}
    packer = _Packer()
    where: dict[str, tuple[str, int]] = {}
    excerpts: dict[str, ChangeExcerpt] = {}
    shown: list[str] = []
    spans_of: dict[str, tuple[int, int]] = {}

    for file in masked.values():
        blocks: list[_Block] = []
        for index, hunk in enumerate(file.hunks):
            # No label yet: the packer numbers an excerpt when it places it,
            # so a label never goes past what the citation pattern can read.
            chunks = _chunks(hunk.lines)
            pieces = [_excerpt("", file.path, chunk) for chunk in chunks]
            spans, begin = [], 0
            for chunk in chunks:
                spans.append((begin, begin + len(chunk)))
                begin += len(chunk)
            blocks.append(_Block(pieces, index, spans))
        placed = packer.place_file(file, blocks)
        for block in blocks:
            for piece, span in zip(block.pieces, block.spans, strict=True):
                if piece.label:
                    excerpts[piece.label] = piece
                    where[piece.label] = (file.path, block.index)
                    spans_of[piece.label] = span
        if placed == 0:
            skipped.append(LeftOut(path=file.path, reason=LeftOutReason.LIMIT))
        else:
            shown.append(file.path)
            if placed < sum(len(block.pieces) for block in blocks):
                skipped.append(LeftOut(path=file.path, reason=LeftOutReason.LIMIT))

    change = Change(
        parts=[ChangePart(labels=p.labels, text=p.text) for p in packer.parts],
        excerpts=excerpts,
        left_out=skipped,
        files=shown,
    )
    change._masked = masked
    change._where = {label: spot for label, spot in where.items() if label in excerpts}
    change._spans = spans_of
    change._prints = {file.path: _fingerprint(file) for file in reviewed}
    return change


def changed_since(repo: Path, change: Change) -> set[str]:
    """Paths whose staged diff is not the one ``change`` was read from."""

    files, _ = _gather(repo)
    now = {file.path: _fingerprint(file) for file in files if _skip_reason(file) is None}
    before = change._prints
    return {
        path
        for path in before.keys() | now.keys()
        if before.get(path) != now.get(path)
    }


def mask_working_lines(path: str, lines: Sequence[tuple[int, str]]) -> list[str]:
    """Lines of a working file as an excerpt of the same lines would hold them.

    Masked and cut like the staged lines, so a line the model saw masked is not
    taken for a changed one when it is compared with the file.
    """

    hunk = mask_hunk(path, [DiffLine("context", number, text) for number, text in lines])
    return [_cut(line.text) for line in hunk]


def versions(
    change: Change, labels: list[str], margin: int | None = None
) -> tuple[str, str]:
    """The code before and after, for the hunks holding these labels.

    With ``margin``, only the lines of those excerpts and ``margin`` lines on
    each side of them, so a problem late in a large hunk is shown with its
    code instead of with the start of the hunk.
    """

    wanted: dict[str, dict[int, list[tuple[int, int]]]] = {}
    for label in labels:
        spot = change._where.get(label)
        if spot is not None:
            wanted.setdefault(spot[0], {}).setdefault(spot[1], []).append(
                change._spans.get(label, (0, 1 << 30))
            )

    before: list[str] = []
    after: list[str] = []
    for path, file in change._masked.items():
        hunks = wanted.get(path)
        if not hunks:
            continue
        before.append(f"File: {mask_path(path)}")
        after.append(f"File: {mask_path(path)}")
        for index in sorted(hunks):
            lines = file.hunks[index].lines
            for start, stop in _windows(hunks[index], len(lines), margin):
                if start > 0:
                    before.append("...")
                    after.append("...")
                for line in lines[start:stop]:
                    if line.side != "added":
                        before.append(line.text)
                    if line.side != "removed":
                        after.append(line.text)
                before.append("...")
                after.append("...")
    return "\n".join(before), "\n".join(after)


def _windows(
    spans: list[tuple[int, int]], size: int, margin: int | None
) -> list[tuple[int, int]]:
    """The line ranges to show: the whole hunk, or the spans with a margin, merged."""

    if margin is None:
        return [(0, size)]
    merged: list[tuple[int, int]] = []
    for start, stop in sorted((max(0, a - margin), min(size, b + margin)) for a, b in spans):
        if merged and start <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], stop))
        else:
            merged.append((start, stop))
    return merged


def _gather(repo: Path) -> tuple[list[FileDiff], list[LeftOut]]:
    """Read the staged diff. Secret-like paths are listed, never requested."""

    root = repo_root(repo)
    staged = list_staged(root)
    protected: list[StagedPath] = []
    left_out: list[LeftOut] = []
    for item in staged:
        if is_secret_staged(item):
            left_out.append(LeftOut(path=displayed(item.path), reason=LeftOutReason.SECRET))
        elif _is_protected(item.path, item.old_path):
            protected.append(item)
            left_out.append(LeftOut(path=displayed(item.path), reason=LeftOutReason.PROTECTED))
    files = [
        # The model and the page take text only, no bytes of a path that are not UTF-8.
        replace(
            file,
            path=displayed(file.path),
            old_path=None if file.old_path is None else displayed(file.old_path),
        )
        for file in parse_diff(staged_diff(root, staged, CONTEXT_LINES, leave_out=protected))
    ]
    return files, left_out


def _is_protected(path: str, old_path: str | None) -> bool:
    """Is the path, or the one a rename came from, in a folder the workspace
    never reads (``.rip``, its old names, ``.git``)? Such files are left out
    like secret files, with a reason of their own."""

    return any(
        is_protected_path(Path(candidate))
        for candidate in (path, old_path)
        if candidate is not None
    )


def _skip_reason(file: FileDiff) -> LeftOutReason | None:
    pure = PurePosixPath(file.path)
    name = pure.name.lower()
    if is_secret_like_name(pure.name) or (
        file.old_path is not None
        and is_secret_like_name(PurePosixPath(file.old_path).name)
    ):
        return LeftOutReason.SECRET
    if _is_protected(file.path, file.old_path):
        return LeftOutReason.PROTECTED
    if file.is_submodule:
        return LeftOutReason.SUBMODULE
    if file.is_binary:
        return LeftOutReason.BINARY
    if is_generated_path(file.path):
        return LeftOutReason.GENERATED
    if name in _LOCK_NAMES or name.endswith(".lock"):
        return LeftOutReason.LOCK
    if pure.suffix.lower() in PROSE_SUFFIXES:
        return LeftOutReason.PROSE
    if not any(line.side != "context" for hunk in file.hunks for line in hunk.lines):
        return LeftOutReason.EMPTY
    return None


def _cut(text: str) -> str:
    if len(text) > _LONG_LINE:
        return text[:_KEPT_OF_LONG_LINE] + _CUT_NOTE
    return text


def _mask_file(file: FileDiff) -> FileDiff:
    # Mask first, then cut: a credential must not be split by the cut.
    hunks = tuple(
        Hunk(
            tuple(
                DiffLine(line.side, line.number, _cut(line.text))
                for line in mask_hunk(file.path, hunk.lines)
            )
        )
        for hunk in file.hunks
    )
    return FileDiff(
        path=file.path,
        old_path=file.old_path,
        hunks=hunks,
        is_binary=file.is_binary,
        is_submodule=file.is_submodule,
        is_deleted=file.is_deleted,
        is_new=file.is_new,
    )


def _fingerprint(file: FileDiff) -> str:
    """A hash of the unmasked diff, so a changed secret still counts as a change."""

    digest = hashlib.sha256()
    for hunk in file.hunks:
        digest.update(b"@@")
        for line in hunk.lines:
            digest.update(f"{line.side}\0{line.number}\0{line.text}\0".encode())
    return digest.hexdigest()


def _chunks(lines: tuple[DiffLine, ...]) -> list[tuple[DiffLine, ...]]:
    """Cut a hunk into the fewest, evenly sized pieces of at most 12 lines."""

    count = ceil(len(lines) / MAX_EXCERPT_LINES)
    size = ceil(len(lines) / count)
    return [lines[start : start + size] for start in range(0, len(lines), size)]


def _excerpt(label: str, path: str, lines: tuple[DiffLine, ...]) -> ChangeExcerpt:
    staged = [line.number for line in lines if line.side != "removed"]
    removed = [line.number for line in lines if line.side == "removed"]
    return ChangeExcerpt(
        label=label,
        path=path,
        start_line=min(staged) if staged else None,
        end_line=max(staged) if staged else None,
        removed_start=min(removed) if removed and not staged else None,
        removed_end=max(removed) if removed and not staged else None,
        text="\n".join(f"{_MARKS[line.side]}{line.text}" for line in lines),
    )


@dataclass
class _Block:
    """The excerpts of one hunk, which stay together when they fit."""

    pieces: list[ChangeExcerpt]
    index: int
    """Which hunk of the file the pieces come from."""

    spans: list[tuple[int, int]]
    """Where each piece lies in the hunk's lines: (first index, one past the last)."""


@dataclass
class _Part:
    labels: list[str] = field(default_factory=list)
    text: str = ""
    path: str = ""
    """The file whose heading the part last showed."""


class _Packer:
    """Fills parts up to the token limit, keeping files and hunks whole if it can."""

    def __init__(self) -> None:
        self.parts: list[_Part] = []
        self.placed = 0
        """How many excerpts have a label: the next one is ``E{placed + 1}``."""

    def place_file(self, file: FileDiff, blocks: list[_Block]) -> int:
        """Place a file's excerpts; returns how many were shown."""

        placed = 0
        everything = [piece for block in blocks for piece in block.pieces]
        if self._try(file, everything):
            return len(everything)
        for block in blocks:
            if self._try(file, block.pieces):
                placed += len(block.pieces)
                continue
            for piece in block.pieces:
                if not self._put(file, [piece]):
                    return placed
                placed += 1
        return placed

    def _try(self, file: FileDiff, pieces: list[ChangeExcerpt]) -> bool:
        """Place ``pieces`` together: in this part, or else in a new one if
        they would fit an empty part. Otherwise leave them to be split."""

        if self._fit_current(file, pieces):
            return True
        fresh = _render(file, pieces, with_heading=True, first=self.placed + 1)
        if count_tokens(fresh) > MAX_PART_TOKENS:
            return False
        return self._new_part(file, pieces)

    def _put(self, file: FileDiff, pieces: list[ChangeExcerpt]) -> bool:
        """Place ``pieces`` in this part if they fit, else start a new one."""

        return self._fit_current(file, pieces) or self._new_part(file, pieces)

    def _fit_current(self, file: FileDiff, pieces: list[ChangeExcerpt]) -> bool:
        if not self.parts:
            return False
        part = self.parts[-1]
        added = _render(
            file, pieces, with_heading=part.path != file.path, first=self.placed + 1
        )
        if count_tokens(part.text + added) > MAX_PART_TOKENS:
            return False
        self._append(part, file, pieces, added)
        return True

    def _new_part(self, file: FileDiff, pieces: list[ChangeExcerpt]) -> bool:
        if len(self.parts) >= MAX_PARTS:
            return False
        part = _Part()
        self.parts.append(part)
        added = _render(file, pieces, with_heading=True, first=self.placed + 1)
        self._append(part, file, pieces, added)
        return True

    def _append(
        self, part: _Part, file: FileDiff, pieces: list[ChangeExcerpt], added: str
    ) -> None:
        part.text += added
        part.path = file.path
        for piece in pieces:
            self.placed += 1
            piece.label = f"E{self.placed}"
            part.labels.append(piece.label)


def _render(
    file: FileDiff, pieces: list[ChangeExcerpt], *, with_heading: bool, first: int
) -> str:
    """The text of ``pieces`` as the part will hold it, numbered from ``first``."""

    out = []
    if with_heading:
        notes = []
        if file.is_new:
            notes.append("(new file)")
        if file.is_deleted:
            notes.append("(deleted)")
        if file.old_path is not None:
            notes.append(f"(was {mask_path(file.old_path)})")
        out.append(" ".join([f"File: {mask_path(file.path)}", *notes]))
    for number, piece in enumerate(pieces, first):
        out.append(f"[E{number}]")
        out.append(piece.text)
    return "\n".join(out) + "\n"
