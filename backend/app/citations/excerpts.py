"""Split the code shown to the model into small excerpts it can cite by label.

Repository content is untrusted text, so everything here stays linear in its size:
a very long line or thousands of blank lines cost one pass each, not one per cut.
Lines are split on "\\n" only, the way chunk content is stored (a chunk's lines
are joined with "\\n", and its ``start_line`` counts the same lines).
"""

import re
from dataclasses import dataclass

MAX_EXCERPT_LINES = 12
MIN_EXCERPT_LINES = 4

_DEFINITION = re.compile(
    r"\s*(?:@|(?:async\s+def|def|class|export|function|const)\b|#{1,6}\s)",
)


@dataclass(frozen=True)
class Piece:
    """One excerpt of a chunk.

    ``shown`` is what the prompt contains, blank lines at its edges included, so
    the pieces of a chunk join back into the chunk. ``text`` is the same without
    those blank lines, and ``start_line``/``end_line`` are the range of ``text``.
    """

    shown: str
    text: str
    start_line: int
    end_line: int


def split_excerpts(content: str, start_line: int) -> list[Piece]:
    """Cut a chunk into pieces of at most 12 lines, preferring natural boundaries."""
    lines = content.split("\n")
    blank = [not line.strip() for line in lines]
    count = len(lines)

    pieces: list[Piece] = []
    position = 0
    while position < count:
        first = position
        while first < count and blank[first]:
            first += 1
        if first == count:
            # Only a blank chunk gets here: blank lines after a cut stay with the piece before.
            return pieces

        if first + MAX_EXCERPT_LINES >= count:
            length = count - first
        else:
            length = _cut_length(lines, blank, first)

        # Blank lines after the cut stay with this piece.
        stop = first + length
        text_end = stop
        while stop < count and blank[stop]:
            stop += 1
        while blank[text_end - 1]:
            text_end -= 1

        pieces.append(
            Piece(
                shown="\n".join(lines[position:stop]),
                text="\n".join(lines[first:text_end]),
                start_line=start_line + first,
                end_line=start_line + text_end - 1,
            )
        )
        position = stop
    return pieces


def _cut_length(lines: list[str], blank: list[bool], first: int) -> int:
    """How many lines from ``first`` the piece takes: the last good place, else the maximum."""
    for length in range(MAX_EXCERPT_LINES, MIN_EXCERPT_LINES - 1, -1):
        following = first + length
        if lines[following - 1].lstrip().startswith("@"):
            continue
        if blank[following] or _DEFINITION.match(lines[following]):
            return length
    return MAX_EXCERPT_LINES
