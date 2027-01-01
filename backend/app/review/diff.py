"""Parse the text of ``git diff --cached`` into files, hunks and numbered lines.

The parser expects the output of ``staged_diff``: paths prefixed ``a/``
and ``b/``, no colour, no external diff drivers. Hunk bodies are read by
the line counts in their ``@@`` header, so a content line that happens to
look like a file header (``--- a/x``) is never mistaken for one.
"""

import re
from dataclasses import dataclass, field, replace
from typing import Literal

from app.review.git import NOT_UTF8

Side = Literal["added", "removed", "context"]

_HUNK_HEADER = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")
_SIMPLE_ESCAPES = {
    "a": 7,
    "b": 8,
    "t": 9,
    "n": 10,
    "v": 11,
    "f": 12,
    "r": 13,
    '"': 34,
    "\\": 92,
}
_OCTAL = "01234567"


@dataclass(frozen=True)
class DiffLine:
    """One line of a hunk. ``number`` is the staged-file line for added and
    context lines, and the committed-file line for removed ones."""

    side: Side
    number: int
    text: str


@dataclass(frozen=True)
class Hunk:
    lines: tuple[DiffLine, ...]


@dataclass(frozen=True)
class FileDiff:
    path: str
    old_path: str | None
    hunks: tuple[Hunk, ...]
    is_binary: bool
    is_submodule: bool
    is_deleted: bool
    is_new: bool = False


@dataclass
class _Entry:
    header: str
    old_path: str | None = None
    new_path: str | None = None
    rename_from: str | None = None
    rename_to: str | None = None
    is_binary: bool = False
    is_deleted: bool = False
    is_new: bool = False
    is_submodule: bool = False
    hunks: list[Hunk] = field(default_factory=list)

    def build(self) -> FileDiff:
        path = (
            self.rename_to
            or self.new_path
            or self.old_path
            or _git_header_path(self.header)
        )
        previous = self.rename_from or (
            self.old_path if self.old_path and self.old_path != path else None
        )
        keep_hunks = not (self.is_submodule or self.is_binary)
        return FileDiff(
            path=path,
            old_path=previous,
            hunks=tuple(self.hunks) if keep_hunks else (),
            is_binary=self.is_binary,
            is_submodule=self.is_submodule,
            is_deleted=self.is_deleted,
            is_new=self.is_new,
        )


def _unquote(raw: str) -> str:
    """Undo git's C-style quoting; unquoted text is returned as it is."""
    if len(raw) < 2 or not (raw.startswith('"') and raw.endswith('"')):
        return raw
    body = raw[1:-1]
    out = bytearray()
    i = 0
    while i < len(body):
        ch = body[i]
        if ch != "\\" or i + 1 >= len(body):
            out += ch.encode("utf-8", errors="surrogateescape")
            i += 1
            continue
        nxt = body[i + 1]
        if nxt in _SIMPLE_ESCAPES:
            out.append(_SIMPLE_ESCAPES[nxt])
            i += 2
        elif nxt in _OCTAL:
            j = 0
            while j < 3 and i + 1 + j < len(body) and body[i + 1 + j] in _OCTAL:
                j += 1
            out.append(int(body[i + 1 : i + 1 + j], 8) & 0xFF)
            i += 1 + j
        else:
            out += ch.encode("utf-8", errors="surrogateescape")
            i += 1
    return out.decode("utf-8", errors="surrogateescape")


def _strip_prefix(path: str) -> str:
    return path[2:] if path[:2] in ("a/", "b/") else path


def _marker_path(line: str) -> str | None:
    """The path on a ``--- `` or ``+++ `` line, or None for /dev/null."""
    raw = line[4:].rstrip("\t")
    if raw == "/dev/null":
        return None
    return _strip_prefix(_unquote(raw))


def _git_header_path(line: str) -> str:
    """Fallback: the path of ``diff --git a/X b/X`` when both halves match."""
    rest = line[len("diff --git ") :]
    if rest.startswith('"'):
        end = 1
        while end < len(rest) and not (rest[end] == '"' and rest[end - 1] != "\\"):
            end += 1
        return _strip_prefix(_unquote(rest[: end + 1]))
    size = (len(rest) - 5) // 2
    if size > 0 and rest[2 : 2 + size] == rest[size + 5 :]:
        return rest[2 : 2 + size]
    marker = rest.rfind(" b/")
    return rest[2:marker] if marker > 0 else rest


def _read_hunk(
    lines: list[str],
    start: int,
    old_no: int,
    old_count: int,
    new_no: int,
    new_count: int,
) -> tuple[Hunk, int]:
    """Read one hunk body by its line counts; returns it and the next index."""
    out: list[DiffLine] = []
    i = start
    while i < len(lines) and (old_count > 0 or new_count > 0):
        line = lines[i]
        if line.startswith("\\"):
            i += 1
            continue
        marker, text = (line[0], line[1:]) if line else (" ", "")
        if marker == "+" and new_count > 0:
            out.append(DiffLine("added", new_no, text))
            new_no += 1
            new_count -= 1
        elif marker == "-" and old_count > 0:
            out.append(DiffLine("removed", old_no, text))
            old_no += 1
            old_count -= 1
        elif marker == " " and old_count > 0 and new_count > 0:
            out.append(DiffLine("context", new_no, text))
            old_no += 1
            new_no += 1
            old_count -= 1
            new_count -= 1
        else:
            break
        i += 1
    while i < len(lines) and lines[i].startswith("\\"):
        i += 1
    return Hunk(tuple(out)), i


def _apply_header_line(entry: _Entry, line: str) -> None:
    if line.startswith("--- "):
        entry.old_path = _marker_path(line)
    elif line.startswith("+++ "):
        entry.new_path = _marker_path(line)
    elif line.startswith("rename from "):
        entry.rename_from = _unquote(line[len("rename from ") :])
    elif line.startswith("rename to "):
        entry.rename_to = _unquote(line[len("rename to ") :])
    elif line.startswith(("Binary files ", "GIT binary patch")):
        entry.is_binary = True
    else:
        if line.startswith("deleted file mode"):
            entry.is_deleted = True
        if line.startswith("new file mode"):
            entry.is_new = True
        if line.endswith(" 160000") and line.startswith(
            ("index ", "new file mode", "old mode", "new mode", "deleted file mode")
        ):
            entry.is_submodule = True


def _readable(hunk: Hunk) -> Hunk:
    """``hunk`` with replacement characters for the bytes that are not UTF-8."""

    return Hunk(
        tuple(
            replace(
                line,
                text=line.text.encode("utf-8", "surrogateescape").decode("utf-8", "replace"),
            )
            for line in hunk.lines
        )
    )


def parse_diff(text: str) -> list[FileDiff]:
    """Parse staged-diff text into one ``FileDiff`` per changed file.

    A path keeps its bytes that are not UTF-8, so that it is the same as in the
    list of staged files. In the lines they are replaced.
    """
    has_other_bytes = NOT_UTF8.search(text) is not None
    lines = [ln[:-1] if ln.endswith("\r") else ln for ln in text.split("\n")]
    entries: list[_Entry] = []
    i = 0
    while i < len(lines):
        line = lines[i]
        if line.startswith("diff --git "):
            entries.append(_Entry(header=line))
            i += 1
            continue
        match = _HUNK_HEADER.match(line)
        if entries and match:
            old_start, old_n, new_start, new_n = match.groups()
            hunk, i = _read_hunk(
                lines,
                i + 1,
                int(old_start),
                1 if old_n is None else int(old_n),
                int(new_start),
                1 if new_n is None else int(new_n),
            )
            entries[-1].hunks.append(_readable(hunk) if has_other_bytes else hunk)
            continue
        if entries:
            _apply_header_line(entries[-1], line)
        i += 1
    return [entry.build() for entry in entries]
