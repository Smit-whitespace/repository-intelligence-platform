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
_KEY_MATERIAL = re.compile(r"[A-Za-z0-9+/=]{40}")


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
    for start, end in credential_spans(text):
        index = bisect_right(starts, start) - 1
        line_end = starts[index + 1] - 1
        rest = text[end : min(line_end, end + _KEY_WINDOW)]
        following = lines[index + 1].text if index + 1 < len(lines) else ""
        token = text[start:end]
        if _looks_real(token, rest, following):
            found.add((lines[index].number, token))
    return sorted(found)


def _looks_real(token: str, rest: str, following: str) -> bool:
    """``rest`` is what follows the token on its line, ``following`` the next
    added line: the body of a private key starts in one of them."""

    if is_placeholder(token):
        return False
    if token.startswith("sk-"):  # CSS class names have this shape too
        return any(c.isdigit() for c in token) and any(c.isupper() for c in token)
    if token.startswith("-----BEGIN"):
        return _has_key_material(rest) or _has_key_material(following[:_KEY_WINDOW])
    return True


def _has_key_material(text: str) -> bool:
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
