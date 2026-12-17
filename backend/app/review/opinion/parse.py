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

_MARKUP = " \t#*_:"
_BULLET = re.compile(r"(?:[-*\u2022]|\d{1,3}[.)])\s")
# A section heading, with or without markup, a number, a note in brackets or a colon.
# Text after it counts only for a colon heading of the problems ("PROBLEMS: PROBLEM: x").
_HEADING = re.compile(
    r"(?:\d{1,2}[.)]\s+)?[#*_\s]{0,8}"
    r"(behaviou?r(?:\s+changes)?|(?:(?:potential|possible)\s+)?problems|issues)"
    r"[#*_\s]{0,8}(?:\([^)\n]{0,40}\))?[#*_\s]{0,8}(:?)[#*_\s]{0,8}",
    re.IGNORECASE,
)
_PROBLEM = re.compile(r"problem[\s\d#]{0,6}(?:\([^)\n]{0,30}\))?[*_]{0,4}\s{0,5}:", re.IGNORECASE)
# Without a colon, only where a problem is expected ("PROBLEM x [E1]").
_PROBLEM_BARE = re.compile(r"problem(?=[\s\d#*_(])[\s\d#]{0,6}(?:\([^)\n]{0,30}\))?[*_]{0,4}\s{0,5}", re.IGNORECASE)
# "The PROBLEM: x": the only place a problem may start after a few words. Further
# into a sentence it is prose ("the code above has a PROBLEM: it is risky").
_PROBLEM_AFTER_THE = re.compile(r"the\s{1,3}PROBLEM[\s\d#]{0,6}[*_]{0,4}\s{0,5}:", re.IGNORECASE)
_FAILS_WHEN = re.compile(r"fails\s{1,5}when[*_]{0,4}\s{0,5}:", re.IGNORECASE)
# At the start of a line the colon may be missing ("FAILS WHEN y", "FAILS WHEN - y").
_FAILS_WHEN_START = re.compile(r"fails\s{1,5}when\b[*_]{0,4}\s{0,5}[:\-\u2013\u2014]?\s{0,5}", re.IGNORECASE)
_NO_PROBLEMS = re.compile(r"no\s{1,5}(?:problems|issues)", re.IGNORECASE)
_LABEL_START = re.compile(r"[`*_\s]{0,6}\[E\d")
_RULE = re.compile(r"[-*_=\s]{3,}")
_EMPHASIS_BEFORE_LABEL = re.compile(r"[*_]{1,3}(?=\[E\d)")
_EMPHASIS_AFTER_LABEL = re.compile(r"(?<=\d\])[*_]{1,3}")
# "In [E1], the code ..." : the In only introduced the label.
_INTRO = re.compile(r"(?:in|at)\s{1,5}(?=[`\[]{1,2}E?\[?E\d)", re.IGNORECASE)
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
    """True when there is a problem or an explicit NO PROBLEMS. Changes alone are not enough:
    an answer with changes and nothing readable after them was probably cut off."""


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
    # A change may continue on the next line.
    open_change: str | None = None
    open_draft: _Draft | None = None

    def close_change() -> None:
        nonlocal open_change
        if open_change is not None:
            _add_change(changes, open_change)
            open_change = None

    def start(text: str, fails_when: str | None = None) -> _Draft:
        draft = _Draft("", fails_when)
        drafts.append(draft)
        _extend_problem(draft, text)
        return draft

    for raw in answer.splitlines():
        line = raw.strip()
        if not line:
            close_change()
            # A blank line after the FAILS WHEN text ends the problem: what follows is prose.
            if open_draft is not None and open_draft.fails_when:
                open_draft = None
            continue
        if line.startswith("```") or _RULE.fullmatch(line):
            close_change()
            continue
        heading = _HEADING.match(line)
        rest = line[heading.end() :] if heading else ""
        if heading and (not rest or heading.group(2)):
            close_change()
            open_draft = None
            section = "behaviour" if heading.group(1).casefold().startswith("behav") else "problems"
            if not rest or section != "problems":
                continue
            line = rest
        found_bullet = _BULLET.match(line)
        body = line[found_bullet.end() :].lstrip() if found_bullet else line
        stripped = body.lstrip(_MARKUP)
        in_problems = section == "problems"
        if _NO_PROBLEMS.match(stripped) or (in_problems and _is_none(stripped)):
            close_change()
            open_draft = None
            explicit_none = True
            continue
        problem = _PROBLEM.match(stripped)
        if problem is None and in_problems:
            problem = _PROBLEM_BARE.match(stripped) or _PROBLEM_AFTER_THE.match(stripped)
        if problem is not None:
            close_change()
            open_draft = start(stripped[problem.end() :])
            continue
        fails = _FAILS_WHEN_START.match(stripped)
        if fails and (in_problems or open_draft is not None):
            if open_draft is None or open_draft.fails_when is not None:
                open_draft = start("", "")
            else:
                open_draft.fails_when = ""
            _extend_problem(open_draft, stripped[fails.end() :])
            continue
        if in_problems and _FAILS_WHEN.search(stripped):
            if open_draft is None or open_draft.fails_when is not None:
                open_draft = start("")
            _extend_problem(open_draft, stripped)
            continue
        if in_problems:
            if found_bullet:
                open_draft = start(body)
            elif open_draft is not None:
                _extend_problem(open_draft, stripped)
            continue
        if open_draft is not None:
            _extend_problem(open_draft, stripped)
            continue
        if section != "behaviour":
            continue
        if found_bullet or _LABEL_START.match(body):
            close_change()
            open_change = body
        elif open_change is not None:
            open_change = f"{open_change} {line}"
    close_change()

    problems = _problems(drafts)
    return RawReview(changes, problems, readable=bool(problems or explicit_none))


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


def _is_none(text: str) -> bool:
    """A bare "None" under the problems heading says there is nothing to report."""
    return len(text) <= 12 and text.casefold().strip(" .!*_") == "none"


def _add_change(changes: list[RawLine], text: str) -> None:
    item = RawLine(_clean(text), labels_in(text))
    if item.text and item not in changes:
        changes.append(item)


def _problems(drafts: list[_Draft]) -> list[RawProblem]:
    found: list[RawProblem] = []
    for draft in drafts:
        fails_when = draft.fails_when or ""
        labels = labels_in(draft.text) or labels_in(fails_when)
        text = _clean(draft.text)
        item = RawProblem(text or _clean(fails_when), labels, "" if not text else _clean(fails_when))
        if item.text and item not in found:
            found.append(item)
    return found[:MAX_PROBLEMS]


def _clean(text: str) -> str:
    """The text without labels, and without what a label leaves behind.

    That is the colon of "[E1]:", the emphasis around "**[E1]**", and an "In" or "At"
    that only introduced the label ("In [E1], the code ...").
    """
    intro = _INTRO.match(text)
    if intro:
        text = text[intro.end() :]
    text = _EMPHASIS_AFTER_LABEL.sub("", _EMPHASIS_BEFORE_LABEL.sub("", text))
    cleaned = without_labels(text).strip().lstrip(":,;. *_").strip()
    return cleaned[:1].upper() + cleaned[1:] if intro else cleaned
