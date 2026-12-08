"""Find the claims and citation labels in a chat answer.

Pure text functions: no repository access, no model calls. A claim is a sentence
that names code (a code span with a letter in it), because that is what a reader
can check against a file.

Answers come from a model, so every step here must stay linear on odd input (long
runs of spaces, thousands of full stops on one line).
"""

import re
from dataclasses import dataclass

LABELS = re.compile(r"\[E\d{1,3}(?:\s*[,–-]\s*E\d{1,3})*\]")

_LABEL = LABELS.pattern
_NUMBER = re.compile(r"E(\d{1,3})")
# Same pattern as MarkdownMessage.tsx, so what the app shows as code is never a claim.
# Public: the checker leaves the same fenced code alone.
FENCE_MARK = "```"
FENCE = re.compile(rf"{FENCE_MARK}(\w+)?\n([\s\S]*?){FENCE_MARK}", re.ASCII)
_CODE_SPAN = re.compile(r"`([^`\n]+)`")
_HEADING = re.compile(r"\s*#{1,6} ")
_BOLD_ONLY = re.compile(r"\s*(?:\*\*[^*]+\*\*|__[^_]+__):?\s*")
_LIST_MARKER = re.compile(r"\s*(?:[-*+]|\d+[.)])\s+")
_ABBREVIATION = re.compile(r"(?<![\w.])(?:e\.g|i\.e|etc|vs|cf|approx)\.$", re.IGNORECASE)
# Long enough for the longest abbreviation ("approx.") and no more, so checking one
# costs the same however long the line is.
_ABBREVIATION_WINDOW = 7
# A label the model wrapped in backticks is still a label.
WRAPPED_LABEL = re.compile(rf"`{_LABEL}`|{_LABEL}")
# A sentence ends at . ! or ?, any closing marks, and any labels that follow, but
# only when the next sentence visibly starts.
_BOUNDARY = re.compile(rf"[.!?][*_)\"']*(?:\s*(?:`{_LABEL}`|{_LABEL}))*(?=\s+[A-Z`*_\"(])")


@dataclass(frozen=True)
class Sentence:
    """One sentence of an answer, exactly as written."""

    text: str
    is_claim: bool
    labels: list[str]


def labels_in(text: str) -> list[str]:
    """Distinct labels in order of appearance, with ranges expanded."""
    # A dict keeps first-seen order, and update() adds a whole range without a Python loop.
    found: dict[int, None] = {}
    for group in LABELS.finditer(text):
        for part in group.group().strip("[]").split(","):
            numbers = [int(n) for n in _NUMBER.findall(part)]
            if len(numbers) == 1:
                found[numbers[0]] = None
            for start, end in zip(numbers, numbers[1:], strict=False):
                # A backwards range such as E5-E3 is a typo: only its two ends count.
                found.update(dict.fromkeys(range(start, end + 1) if start <= end else (start, end)))
    return [f"E{number}" for number in found]


def without_labels(answer: str) -> str:
    """The answer with each label group, its wrapping backticks and the spaces before it removed."""
    # Spaces are trimmed from the text before each label rather than matched by a
    # pattern, because a pattern retried at every space of a long run is quadratic.
    pieces: list[str] = []
    last = 0
    for label in WRAPPED_LABEL.finditer(answer):
        pieces.append(answer[last : label.start()].rstrip(" \t"))
        last = label.end()
    pieces.append(answer[last:])
    return "".join(pieces)


def split_sentences(answer: str) -> list[Sentence]:
    """Split an answer into sentences, marking which ones are claims."""
    # Line breaks keep offsets intact and make a sentence end where a fence starts.
    masked = FENCE.sub(lambda m: "\n" * len(m.group()), answer)
    sentences: list[Sentence] = []
    offset = 0
    for line in masked.splitlines(keepends=True):
        sentences.extend(_split_line(answer, masked, offset, offset + len(line.rstrip("\r\n"))))
        offset += len(line)
    return sentences


def _split_line(answer: str, masked: str, start: int, end: int) -> list[Sentence]:
    line = masked[start:end]
    if not line.strip() or _HEADING.match(line) or _BOLD_ONLY.fullmatch(line):
        return []
    marker = _LIST_MARKER.match(line)
    begin = start + (marker.end() if marker else 0)
    # Code spans are overwritten so a dot inside one (a file name) never ends a sentence.
    filler = _CODE_SPAN.sub(lambda m: "`" + _fill(m.group(1)) + "`", masked[begin:end])
    sentences: list[Sentence] = []
    piece_start = 0
    for boundary in [*_BOUNDARY.finditer(filler), None]:
        if boundary is None:
            piece_end = len(filler)
        else:
            stop = boundary.start() + 1
            if _ABBREVIATION.search(filler, max(0, stop - _ABBREVIATION_WINDOW), stop):
                continue
            piece_end = boundary.end()
        text = answer[begin + piece_start : begin + piece_end].strip()
        if text:
            sentences.append(Sentence(text, _is_claim(text), labels_in(text)))
        piece_start = piece_end
    return sentences


def _fill(code: str) -> str:
    """Same-length filler for a code span's inside, keeping labels so they can end a sentence."""
    return re.sub(rf"({_LABEL})|.", lambda m: m.group(1) or "x", code)


def _is_claim(sentence: str) -> bool:
    """True when a code span, apart from labels, still contains a letter."""
    return any(
        re.search(r"[^\W\d_]", LABELS.sub("", span.group(1))) for span in _CODE_SPAN.finditer(sentence)
    )
