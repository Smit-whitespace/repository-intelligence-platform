"""Find the claims and citation labels in a chat answer.

Pure text functions: no repository access, no model calls. A claim is a sentence
that names code (a code span with a letter in it), because that is what a reader
can check against a file.
"""

import re
from dataclasses import dataclass

LABELS = re.compile(r"\[E\d{1,3}(?:\s*[,–-]\s*E\d{1,3})*\]")

_LABEL = LABELS.pattern
_NUMBER = re.compile(r"E(\d{1,3})")
# Same pattern as MarkdownMessage.tsx, so what the app shows as code is never a claim.
_FENCE = re.compile(r"```(\w+)?\n([\s\S]*?)```", re.ASCII)
_CODE_SPAN = re.compile(r"`([^`\n]+)`")
_HEADING = re.compile(r"\s*#{1,6} ")
_BOLD_ONLY = re.compile(r"\s*(?:\*\*[^*]+\*\*|__[^_]+__):?\s*")
_LIST_MARKER = re.compile(r"\s*(?:[-*+]|\d+[.)])\s+")
_ABBREVIATION = re.compile(r"(?<![\w.])(?:e\.g|i\.e|etc|vs|cf|approx)\.$", re.IGNORECASE)
# A sentence ends at . ! or ?, any closing marks, and any labels that follow, but
# only when the next sentence visibly starts.
_BOUNDARY = re.compile(rf"[.!?][*_)\"']*(?:\s*{_LABEL})*(?=\s+[A-Z`*_\"(])")
_LABEL_WITH_SPACE = re.compile(rf"[ \t]*(?:`{_LABEL}`|{_LABEL})")


@dataclass(frozen=True)
class Sentence:
    """One sentence of an answer, exactly as written."""

    text: str
    is_claim: bool
    labels: list[str]


def labels_in(text: str) -> list[str]:
    """Distinct labels in order of appearance, with ranges expanded."""
    found: list[str] = []
    for group in LABELS.finditer(text):
        for part in group.group().strip("[]").split(","):
            numbers = [int(n) for n in _NUMBER.findall(part)]
            expanded: list[int] = []
            for start, end in zip(numbers, numbers[1:], strict=False):
                # A backwards range such as E5-E3 is a typo, not a request for E5, E4, E3.
                expanded += range(start, end + 1) if start <= end else [start, end]
            for number in expanded or numbers:
                label = f"E{number}"
                if label not in found:
                    found.append(label)
    return found


def without_labels(answer: str) -> str:
    """The answer with each label group, its wrapping backticks and the spaces before it removed."""
    return _LABEL_WITH_SPACE.sub("", answer)


def split_sentences(answer: str) -> list[Sentence]:
    """Split an answer into sentences, marking which ones are claims."""
    masked = _FENCE.sub(lambda m: re.sub(r"[^\n]", " ", m.group()), answer)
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
    filler = _CODE_SPAN.sub(lambda m: "`" + "x" * len(m.group(1)) + "`", masked[begin:end])
    sentences: list[Sentence] = []
    piece_start = 0
    for boundary in [*_BOUNDARY.finditer(filler), None]:
        if boundary is None:
            piece_end = len(filler)
        elif _ABBREVIATION.search(filler[: boundary.start() + 1]):
            continue
        else:
            piece_end = boundary.end()
        text = answer[begin + piece_start : begin + piece_end].strip()
        if text:
            sentences.append(Sentence(text, _is_claim(text), labels_in(text)))
        piece_start = piece_end
    return sentences


def _is_claim(sentence: str) -> bool:
    """True when a code span, apart from labels, still contains a letter."""
    return any(
        re.search(r"[^\W\d_]", LABELS.sub("", span.group(1))) for span in _CODE_SPAN.finditer(sentence)
    )
