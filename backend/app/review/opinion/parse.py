"""Read the answers of the reviewing model.

Small models do not keep to a format, so the reader accepts headings in any case,
with or without markup, bullets of any kind, and labels anywhere in a line. It
never fails: what it cannot read is left out, and ``readable`` says whether
anything was found. Every pattern is anchored or bounded, so a 16,000 character
answer of one repeated character costs one pass.
"""

import re
from dataclasses import dataclass

from app.citations.claims import labels_in, without_labels

MAX_PROBLEMS = 3

_BEHAVIOUR = frozenset({"behaviour", "behavior"})
_PROBLEMS = frozenset({"problems"})
_MARKUP = " \t#*_:"
_BULLET = re.compile(r"(?:[-*•]|\d{1,3}[.)])\s")
_PROBLEM = re.compile(r"problem[\s\d]{0,5}[*_]*\s{0,5}:", re.IGNORECASE)
_FAILS_WHEN = re.compile(r"fails\s{1,5}when[*_]{0,4}\s{0,5}:", re.IGNORECASE)
_NO_PROBLEMS = re.compile(r"no\s{1,5}problems", re.IGNORECASE)
_VERDICT = re.compile(r"verdict\W{0,20}(confirmed|rejected)", re.IGNORECASE)
_ANY_VERDICT_WORD = re.compile(r"confirmed|rejected", re.IGNORECASE)


@dataclass(frozen=True)
class RawLine:
    text: str
    labels: list[str]
    """Cited labels, removed from ``text``."""


@dataclass(frozen=True)
class RawProblem:
    text: str
    labels: list[str]
    fails_when: str


@dataclass(frozen=True)
class RawReview:
    changes: list[RawLine]
    problems: list[RawProblem]
    readable: bool
    """True when there is a change, a problem or an explicit NO PROBLEMS."""


@dataclass
class _Draft:
    """A problem still being read: its text may continue on the next line."""

    text: str
    fails_when: str | None = None


def parse_review(answer: str) -> RawReview:
    changes: list[RawLine] = []
    drafts: list[_Draft] = []
    section = ""
    explicit_none = False
    # A bullet of the behaviour section may continue on the next line.
    open_change: str | None = None
    open_draft: _Draft | None = None

    def close_change() -> None:
        nonlocal open_change
        if open_change is not None:
            _add_change(changes, open_change)
            open_change = None

    for raw in answer.splitlines():
        line = raw.strip()
        if not line:
            continue
        heading = line.strip(_MARKUP).casefold() if len(line) <= 40 else ""
        if heading in _BEHAVIOUR or heading in _PROBLEMS:
            close_change()
            open_draft = None
            section = "behaviour" if heading in _BEHAVIOUR else "problems"
            continue
        found_bullet = _BULLET.match(line)
        body = line[found_bullet.end() :].lstrip() if found_bullet else line
        stripped = body.lstrip(_MARKUP)
        if _NO_PROBLEMS.match(stripped):
            close_change()
            open_draft = None
            explicit_none = True
            continue
        problem = _PROBLEM.match(stripped)
        if problem:
            close_change()
            open_draft = _Draft("")
            drafts.append(open_draft)
            _extend_problem(open_draft, stripped[problem.end() :])
            continue
        fails = _FAILS_WHEN.search(stripped)
        if fails and open_draft is not None and stripped[: fails.start()].strip(_MARKUP) == "":
            open_draft.fails_when = ""
            _extend_problem(open_draft, stripped[fails.end() :])
            continue
        if open_draft is not None:
            _extend_problem(open_draft, stripped)
            continue
        if section != "behaviour":
            continue
        if found_bullet:
            close_change()
            open_change = body
        elif open_change is not None:
            open_change = f"{open_change} {line}"
    close_change()

    problems = _problems(drafts)
    return RawReview(changes, problems, readable=bool(changes or problems or explicit_none))


def parse_verdict(answer: str) -> tuple[bool | None, str]:
    """The verdict of a second look (None when there is none) and the explanation without it."""
    verdict: bool | None = None
    kept: list[str] = []
    for line in answer.splitlines():
        found = _VERDICT.search(line)
        # A line naming both words is the instructions repeated, not a verdict.
        if found and len(set(map(str.casefold, _ANY_VERDICT_WORD.findall(line)))) == 1:
            verdict = found.group(1).casefold() == "confirmed"
            continue
        kept.append(line)
    return verdict, "\n".join(kept).strip()


def _extend_problem(draft: _Draft, text: str) -> None:
    """Add text to the problem, or to its FAILS WHEN once that has started. A same-line FAILS WHEN splits it."""
    fails = _FAILS_WHEN.search(text) if draft.fails_when is None else None
    if fails:
        text, rest = text[: fails.start()], text[fails.end() :]
        draft.text = _join(draft.text, text)
        draft.fails_when = _join("", rest)
    elif draft.fails_when is None:
        draft.text = _join(draft.text, text)
    else:
        draft.fails_when = _join(draft.fails_when, text)


def _join(first: str, second: str) -> str:
    second = second.strip(" \t*_")
    return f"{first} {second}".strip() if first else second


def _add_change(changes: list[RawLine], text: str) -> None:
    item = RawLine(_clean(text), labels_in(text))
    if item.text and item not in changes:
        changes.append(item)


def _problems(drafts: list[_Draft]) -> list[RawProblem]:
    found: list[RawProblem] = []
    for draft in drafts:
        fails_when = draft.fails_when or ""
        labels = labels_in(draft.text) or labels_in(fails_when)
        item = RawProblem(_clean(draft.text), labels, _clean(fails_when))
        if item.text and item not in found:
            found.append(item)
    return found[:MAX_PROBLEMS]


def _clean(text: str) -> str:
    """The text without labels, and without the colon a label such as "[E1]:" leaves behind."""
    return without_labels(text).strip().lstrip(":").strip()
