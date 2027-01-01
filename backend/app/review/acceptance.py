"""Acceptance notes: a developer accepts a finding with a comment.

The syntax is documented in ``rip review --help`` only. Nothing in this
package prints it, so the review output never teaches the way around it.
"""

import re
from dataclasses import dataclass

from app.review.diff import FileDiff
from app.review.models import Finding

KNOWN_IDS = frozenset(
    {
        "RIP-S1",
        "RIP-S2",
        "RIP-S3",
        "RIP-S4",
        "RIP-T1",
        "RIP-T2",
        "RIP-T3",
        "RIP-T4",
        "RIP-E1",
        "RIP-E2",
        "RIP-B1",
        "RIP-B2",
        "RIP-B3",
        "RIP-G1",
    }
)
MIN_REASON_WORDS = 3

_MARKER = re.compile(r"rip:\s*accepted\b(.*)$", re.IGNORECASE)
_BODY = re.compile(r"^\s*(RIP-[A-Z]\d)\b\s*(?:[—–-]+\s*(.*))?$")
_COMMENT_CLOSERS = ("*/", "-->", "}")

NOTE_MESSAGE = (
    "invalid acceptance note: it needs a known check ID and a reason of "
    f"at least {MIN_REASON_WORDS} words, so it accepts nothing; "
    "see `rip review --help`"
)


@dataclass(frozen=True)
class AcceptanceNote:
    check_id: str
    reason: str
    line: int


def parse_notes(fd: FileDiff) -> tuple[list[AcceptanceNote], list[Finding]]:
    """Read the notes on the added lines of ``fd``.

    Returns the valid notes and an informational ``RIP-NOTE`` finding for
    every invalid one.
    """

    notes: list[AcceptanceNote] = []
    invalid: list[Finding] = []
    if fd.is_binary or fd.is_submodule or fd.is_deleted:
        return notes, invalid
    for hunk in fd.hunks:
        for line in hunk.lines:
            if line.side != "added":
                continue
            marker = _MARKER.search(line.text)
            if marker is None:
                continue
            note = _parse_body(marker.group(1), line.number)
            if note is None:
                invalid.append(
                    Finding(
                        "RIP-NOTE",
                        fd.path,
                        line.number,
                        "added",
                        NOTE_MESSAGE,
                        informational=True,
                        can_accept=False,
                    )
                )
            else:
                notes.append(note)
    return notes, invalid


def _without_closers(text: str) -> str:
    """``text`` without the spaces and the ends of a comment that it ends with.

    Read once, from its end: the line can hold many thousand spaces.
    """

    end = len(text)

    while True:
        while end and text[end - 1].isspace():
            end -= 1

        closer = next((item for item in _COMMENT_CLOSERS if text.endswith(item, 0, end)), None)

        if closer is None:
            return text[:end]

        end -= len(closer)


def _parse_body(rest: str, line: int) -> AcceptanceNote | None:
    match = _BODY.match(_without_closers(rest))
    if match is None or match.group(1) not in KNOWN_IDS:
        return None
    reason = (match.group(2) or "").strip()
    if len(reason.split()) < MIN_REASON_WORDS:
        return None
    return AcceptanceNote(match.group(1), reason, line)
