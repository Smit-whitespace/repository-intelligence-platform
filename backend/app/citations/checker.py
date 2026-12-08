"""Check an answer's citations against the files as they are now.

"Cited" here means one thing: the lines the answer points at are in the file at
this moment, word for word. It never means the claim is true.

The answer and the repository are untrusted text, so every step stays linear in
their size and nothing here raises on odd input. When a check cannot be made
(the project will not open, the file is gone or cannot be read) the citation is
``stale``, never ``valid``.
"""

import re
from collections.abc import Callable, Sequence
from pathlib import Path

from app.citations.claims import FENCE, WRAPPED_LABEL, labels_in, split_sentences
from app.citations.models import (
    AnswerCitations,
    CitationStatus,
    CitedExcerpt,
    Claim,
    ClaimStatus,
    Excerpt,
    ShownRange,
    UnverifiedReason,
)
from app.workspace.exceptions import WorkspaceError
from app.workspace.service import RepositoryWorkspace

MAX_LABELS_PER_CLAIM = 3

# Excerpts at most this many lines apart are shown as one range: two lines is the
# blank space between two functions.
_MERGE_GAP = 2


class CitationChecker:
    """Checks every label of an answer against the project's files."""

    def __init__(self, open_workspace: Callable[[str | Path], RepositoryWorkspace]) -> None:
        self._open_workspace = open_workspace

    def check(
        self,
        answer: str,
        excerpts: Sequence[Excerpt],
        root_directory: str | None,
    ) -> AnswerCitations:
        """Say which claims of the answer are cited, and what each label points at."""
        by_label = {excerpt.label: excerpt for excerpt in excerpts}
        # Fenced code is shown as code, so a label written there is not a citation.
        used = labels_in(FENCE.sub("\n", answer))

        statuses = _Statuses(self._open_workspace, root_directory, by_label)
        cited = {label: statuses.cited(label) for label in used}

        claims = [
            _judge(sentence.text, sentence.labels, cited)
            for sentence in split_sentences(answer)
            if sentence.is_claim
        ]
        return AnswerCitations(claims=claims, excerpts=cited, shown=_shown(excerpts))


def with_paths(answer: str, citations: AnswerCitations) -> str:
    """Write each known label as ``[path:start-end]``, leaving fenced code alone.

    A label group such as ``[E1, E9]`` becomes one reference per label, and an
    unknown label stays as written. A label the model wrapped in backticks loses
    them: the path is not code, and left in place they would turn the text into a
    code span. A group of more than ``MAX_LABELS_PER_CLAIM`` labels is left as
    written: the checker calls such a claim too broad, and expanding ``[E1-E999]``
    would make the result a thousand times longer than the answer.
    """

    def rewrite(group: re.Match[str]) -> str:
        labels = labels_in(group.group())
        if len(labels) > MAX_LABELS_PER_CLAIM:
            return group.group()
        return "".join(_reference(label, citations) for label in labels)

    pieces: list[str] = []
    last = 0
    for fence in FENCE.finditer(answer):
        pieces.append(WRAPPED_LABEL.sub(rewrite, answer[last : fence.start()]))
        pieces.append(fence.group())
        last = fence.end()
    pieces.append(WRAPPED_LABEL.sub(rewrite, answer[last:]))
    return "".join(pieces)


def _reference(label: str, citations: AnswerCitations) -> str:
    known = citations.excerpts.get(label)
    if known is None or known.path is None or known.start_line is None or known.end_line is None:
        return f"[{label}]"
    lines = (
        str(known.start_line)
        if known.start_line == known.end_line
        else f"{known.start_line}-{known.end_line}"
    )
    return f"[{known.path}:{lines}]"


class _Statuses:
    """What each label points at, looked up once and only when it is cited."""

    def __init__(
        self,
        open_workspace: Callable[[str | Path], RepositoryWorkspace],
        root_directory: str | None,
        by_label: dict[str, Excerpt],
    ) -> None:
        self._open_workspace = open_workspace
        self._root_directory = root_directory
        self._by_label = by_label
        self._workspace: RepositoryWorkspace | None = None
        self._tried = False

    def cited(self, label: str) -> CitedExcerpt:
        excerpt = self._by_label.get(label)
        if excerpt is None:
            return CitedExcerpt(status=CitationStatus.UNKNOWN)
        return CitedExcerpt(
            path=excerpt.path,
            start_line=excerpt.start_line,
            end_line=excerpt.end_line,
            status=CitationStatus.VALID if self._still_there(excerpt) else CitationStatus.STALE,
        )

    def _still_there(self, excerpt: Excerpt) -> bool:
        workspace = self._get_workspace()
        if workspace is None:
            return False
        try:
            read = workspace.read_file(excerpt.path, excerpt.start_line, excerpt.end_line)
        except (WorkspaceError, OSError):
            return False
        # A cap on the read must never make a shorter text look like the cited one.
        if (
            read.truncated
            or read.start_line != excerpt.start_line
            or read.end_line != excerpt.end_line
        ):
            return False
        return _lines(read.content) == _lines(excerpt.text)

    def _get_workspace(self) -> RepositoryWorkspace | None:
        # Opened once, and only when a known label is cited.
        if not self._tried:
            self._tried = True
            if self._root_directory:
                try:
                    self._workspace = self._open_workspace(self._root_directory)
                except (WorkspaceError, OSError):
                    self._workspace = None
        return self._workspace


def _lines(text: str) -> str:
    """The text with every line ending as ``\\n`` and none after the last line."""
    return text.replace("\r\n", "\n").replace("\r", "\n").removesuffix("\n")


def _judge(text: str, labels: list[str], cited: dict[str, CitedExcerpt]) -> Claim:
    statuses = [cited[label].status for label in labels]
    if len(labels) > MAX_LABELS_PER_CLAIM:
        return _unverified(text, labels, UnverifiedReason.TOO_BROAD)
    if CitationStatus.VALID in statuses:
        return Claim(text=text, status=ClaimStatus.CITED, labels=labels)
    if CitationStatus.STALE in statuses:
        return _unverified(text, labels, UnverifiedReason.STALE)
    if labels:
        return _unverified(text, labels, UnverifiedReason.UNKNOWN)
    return _unverified(text, labels, UnverifiedReason.MISSING)


def _unverified(text: str, labels: list[str], reason: UnverifiedReason) -> Claim:
    return Claim(text=text, status=ClaimStatus.UNVERIFIED, reason=reason, labels=labels)


def _shown(excerpts: Sequence[Excerpt]) -> list[ShownRange]:
    """Every range the model was given: files in prompt order, nearby ranges merged."""
    spans: dict[str, list[tuple[int, int]]] = {}
    for excerpt in excerpts:
        spans.setdefault(excerpt.path, []).append((excerpt.start_line, excerpt.end_line))

    shown: list[ShownRange] = []
    for path, ranges in spans.items():
        start, end = None, None
        for first, last in sorted(ranges):
            if start is not None and end is not None and first <= end + _MERGE_GAP + 1:
                end = max(end, last)
                continue
            if start is not None and end is not None:
                shown.append(ShownRange(path=path, start_line=start, end_line=end))
            start, end = first, last
        if start is not None and end is not None:
            shown.append(ShownRange(path=path, start_line=start, end_line=end))
    return shown
