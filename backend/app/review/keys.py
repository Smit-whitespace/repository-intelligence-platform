"""RIP-S4: a key of a known shape added to an ordinary file.

Test and example files belong to RIP-S1 and RIP-S2. Every other text file is
looked at, generated files and very long lines included, so padding cannot
hide a key. The shapes are the shared ones; this check alone is stricter about
them, because it runs on all code.
"""

import re
from bisect import bisect_right
from itertools import accumulate
from pathlib import PurePosixPath

from app.review.diff import DiffLine, FileDiff
from app.review.models import Finding
from app.review.paths import classify_path
from app.review.secrets import added_lines
from app.review.values import credential_spans, is_placeholder, mask_value

_NO_COMMENT_SUFFIXES = frozenset({".json", ".ipynb", ".csv"})
"""Formats that cannot hold an acceptance note."""

_IGNORED_IN_KEY = re.compile(r"""\\+n|["'\s]""")
_KEY_WINDOW = 1000
"""How far after its header the body of a private key may start on a line."""
_KEY_LENGTH = 40
_KEY_MATERIAL = re.compile(rf"[A-Za-z0-9+/=]{{{_KEY_LENGTH}}}")
_KEY_HEADER = "-----BEGIN"
_DIGIT = re.compile(r"[0-9]")


def check_ordinary_keys(files: list[FileDiff]) -> list[Finding]:
    findings: list[Finding] = []
    for file in files:
        kind = classify_path(file.path)
        if kind.is_test or kind.is_example or kind.is_excluded:
            continue
        without_note = PurePosixPath(file.path).suffix.lower() in _NO_COMMENT_SUFFIXES
        findings.extend(
            Finding(
                "RIP-S4",
                file.path,
                number,
                "added",
                _message(token),
                accept_without_note=without_note,
            )
            for number, token in _real_keys(list(added_lines(file)))
        )
    return findings


def _real_keys(lines: list[DiffLine]) -> list[tuple[int, str]]:
    """Each different real-looking key of each line, with its line number.

    The lines are searched as one text: no shape spans two lines, and one
    search is much faster than one for each line."""

    text = "\n".join(line.text for line in lines)
    starts = list(accumulate((len(line.text) + 1 for line in lines), initial=0))
    found: set[tuple[int, str]] = set()
    real: dict[str, bool] = {}  # each token is judged once, however often it is repeated
    for start, end in credential_spans(text):
        token = text[start:end]
        if token not in real:
            real[token] = _looks_real(token)
        if not real[token]:
            continue
        following = bisect_right(starts, start)  # the line after the token's own
        if token.startswith(_KEY_HEADER) and not (
            _has_key_material(text, end, starts[following] - 1)
        ):
            continue
        found.add((lines[following - 1].number, token))
    return sorted(found)


def _looks_real(token: str) -> bool:
    # CSS class names have the ``sk-`` shape too.
    if token.startswith("sk-") and (token.islower() or not _DIGIT.search(token)):
        return False
    return not is_placeholder(token)


def _has_key_material(text: str, end: int, line_end: int) -> bool:
    """Whether the body of a private key follows the header that ends at
    ``end``, on the rest of its line or on the next one. The search stops at
    the next header, because a body belongs to the last header before it."""

    limit = min(line_end, end + _KEY_WINDOW)
    next_header = text.find(_KEY_HEADER, end, limit)
    if next_header != -1:
        return _is_key_material(text[end:next_header])
    if _is_key_material(text[end:limit]):
        return True
    next_line = text[line_end + 1 : line_end + 1 + _KEY_WINDOW].partition("\n")[0]
    return _is_key_material(next_line.partition(_KEY_HEADER)[0])


def _is_key_material(text: str) -> bool:
    if len(text) < _KEY_LENGTH:
        return False
    return _KEY_MATERIAL.search(_IGNORED_IN_KEY.sub("", text)) is not None


def _message(token: str) -> str:
    message = (
        f"looks like a real key or token: {mask_value(token)}. "
        "Move it to an environment variable. "
        "If it was ever pushed, replace the key."
    )
    if token.startswith("AIza"):
        message += " Firebase web keys look the same and are public by design."
    return message
