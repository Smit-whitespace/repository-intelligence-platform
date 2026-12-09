"""Which cited excerpts no longer match the files as they are on disk.

The opinion is about the staged lines. The person may have kept editing since,
so the page says for which excerpts the working file differs. Only the added
and kept lines are compared: they are the ones a working file also holds.
"""

from collections.abc import Callable, Mapping

from app.review.opinion.change import mask_working_lines
from app.review.opinion.models import ChangeExcerpt

ReadLines = Callable[[str, int, int], list[str] | None]
"""(path, first line, last line) to those lines of the working file, or ``None``
if the file cannot be read (deleted, not text, refused)."""


def changed_in_working_copy(
    excerpts: Mapping[str, ChangeExcerpt],
    read_lines: ReadLines,
) -> list[str]:
    """The labels whose staged lines differ from the same lines of the working file."""

    return [
        label
        for label, excerpt in excerpts.items()
        if _differs(excerpt, read_lines)
    ]


def _differs(excerpt: ChangeExcerpt, read_lines: ReadLines) -> bool:
    # Only removed lines: nothing of it can be in the working file.
    if excerpt.start_line is None or excerpt.end_line is None:
        return False

    staged = [
        line[1:].rstrip("\r")
        for line in excerpt.text.split("\n")
        if not line.startswith("-")
    ]
    working = read_lines(excerpt.path, excerpt.start_line, excerpt.end_line)
    if working is None or len(working) != len(staged):
        return True

    masked = mask_working_lines(
        excerpt.path,
        [(excerpt.start_line + offset, text) for offset, text in enumerate(working)],
    )
    return [text.rstrip("\r") for text in masked] != staged
