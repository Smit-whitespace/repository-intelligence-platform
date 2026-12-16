"""The model's opinion as text for a terminal and as data for JSON.

Everything that came from the model or the repository (its sentences, paths,
the model's name) is neutralised like the pattern report: credentials and the
acceptance syntax are masked and control characters escaped. A line's place
is built from the excerpts it cites, never from what the model wrote.
"""

import unicodedata
from typing import Any

from app.citations.models import ClaimStatus
from app.review.opinion.models import (
    ChangeExcerpt,
    LeftOutReason,
    Opinion,
    OpinionLine,
    Problem,
    SecondLook,
)
from app.review.report import printable, safe_text, terminal_text

_PAGE_ESCAPED = frozenset({"Cf", "Zl", "Zp"})
_UNCHECKED = " (not checked a second time)"
_REJECTED = " (rejected in the second look)"


def render_opinion(opinion: Opinion, *, show_all: bool) -> str:
    unreadable = [item.path for item in opinion.left_out if item.reason is LeftOutReason.UNREADABLE]
    out: list[str] = []

    if not opinion.files and not opinion.changes and not opinion.problems and not unreadable:
        out.append("Nothing to review: no staged changes the model can read.")
        out.extend(_footer(opinion, reviewed=False))
        return "\n".join(out) + "\n"

    out.append(
        f"Opinion of {terminal_text(opinion.model)} on {terminal_text(opinion.runs_on)}. "
        "It saw only the staged changes. It can be wrong."
    )

    if opinion.changes:
        out += ["", "What changed — check that you meant each of these"]
        out.extend(_line(item, opinion.excerpts) for item in opinion.changes)

    out.append("")
    if opinion.problems and show_all:
        out.append(f"Possible problems ({len(opinion.problems)})")
        for problem in opinion.problems:
            out.extend(_problem(problem, opinion.excerpts))
    elif opinion.problems:
        # The model raised problems on many correct changes in RIP's own
        # measurement, so they are only a count until the reader asks.
        raised = len(opinion.problems)
        noun = "possible problem" if raised == 1 else "possible problems"
        count = {look: 0 for look in SecondLook}
        for item in opinion.problems:
            count[item.second_look] += 1
        out.append(
            "Possible problems are hidden by default: in RIP's tests the model raised "
            "them on many correct changes too."
        )
        # A problem that was never checked is not one that passed its check.
        out.append(
            f"The model raised {raised} {noun}: "
            f"{count[SecondLook.CONFIRMED]} confirmed by its second look, "
            f"{count[SecondLook.REJECTED]} rejected, "
            f"{count[SecondLook.NOT_CHECKED]} not checked. --all shows them."
        )
    elif unreadable:
        out.append(f"The model gave no clear answer about problems in {len(unreadable)} file(s).")
    else:
        out.append("The model reported no problem. That does not mean there is none.")

    if unreadable:
        out.append(
            "No clear answer about problems in: "
            + ", ".join(terminal_text(path) for path in unreadable)
        )
    out.extend(_footer(opinion, reviewed=True))
    return "\n".join(out) + "\n"


def opinion_data(opinion: Opinion) -> dict[str, object]:
    """The whole opinion for the page, MCP and ``rip review --ask-model --json``,
    rejected problems included.

    Every text is masked, and bidi controls, C1 controls and line or paragraph
    separators are escaped as the terminal does, because a page shows the
    decoded text. A line break or tab inside a text stays as it is.
    """

    data: dict[str, object] = _masked(opinion.model_dump(mode="json"))
    return data


def _page_text(text: str) -> str:
    out: list[str] = []
    for ch in safe_text(text):
        category = unicodedata.category(ch)
        if category in _PAGE_ESCAPED or (category == "Cc" and ord(ch) >= 0x7F):
            out.append(printable(ch))
        else:
            out.append(ch)
    return "".join(out)


def _masked(value: Any) -> Any:
    if isinstance(value, str):
        return _page_text(value)
    if isinstance(value, list):
        return [_masked(item) for item in value]
    if isinstance(value, dict):
        return {key: _masked(item) for key, item in value.items()}
    return value


def _footer(opinion: Opinion, *, reviewed: bool) -> list[str]:
    left = [
        f"{terminal_text(item.path)} ({terminal_text(item.reason.value)})"
        for item in opinion.left_out
        if item.reason is not LeftOutReason.UNREADABLE
    ]
    parts: list[str] = []
    if reviewed:
        count = len(opinion.files)
        noun = "file" if count == 1 else "files"
        parts.append(f"Reviewed {count} {noun} in {opinion.seconds:.0f} s.")
    if left:
        parts.append("Not reviewed: " + ", ".join(left))
    return [" ".join(parts)] if parts else []


def _line(item: OpinionLine, excerpts: dict[str, ChangeExcerpt]) -> str:
    return f"  {_place(item, excerpts)}   {terminal_text(item.text)}"


def _problem(problem: Problem, excerpts: dict[str, ChangeExcerpt]) -> list[str]:
    note = ""
    if problem.second_look is SecondLook.NOT_CHECKED:
        note = _UNCHECKED
    elif problem.second_look is SecondLook.REJECTED:
        note = _REJECTED
    rows = [
        f"  {_place(problem, excerpts)}   {terminal_text(problem.text)}{note}",
        f"      Fails when: {terminal_text(problem.fails_when)}",
    ]
    if problem.second_look is not SecondLook.NOT_CHECKED:
        explanation = terminal_text(problem.explanation)
        rows.append(f"      Second look: {problem.second_look.value}. {explanation}".rstrip())
    return rows


def _place(item: OpinionLine, excerpts: dict[str, ChangeExcerpt]) -> str:
    if item.status is not ClaimStatus.CITED:
        return "unverified"
    places = _merged([excerpts[label] for label in item.labels if label in excerpts])
    return ", ".join(places) if places else "unverified"


def _merged(cited: list[ChangeExcerpt]) -> list[str]:
    """One place per run of touching excerpts of the same file and kind."""

    runs: dict[tuple[str, bool], list[tuple[int, int]]] = {}
    for excerpt in cited:
        if excerpt.start_line is not None and excerpt.end_line is not None:
            key, span = (excerpt.path, False), (excerpt.start_line, excerpt.end_line)
        elif excerpt.removed_start is not None and excerpt.removed_end is not None:
            key, span = (excerpt.path, True), (excerpt.removed_start, excerpt.removed_end)
        else:
            continue
        runs.setdefault(key, []).append(span)

    places: list[str] = []
    for (path, removed), spans in runs.items():
        merged: list[tuple[int, int]] = []
        for start, end in sorted(spans):
            if merged and start <= merged[-1][1] + 1:
                merged[-1] = (merged[-1][0], max(merged[-1][1], end))
            else:
                merged.append((start, end))
        for start, end in merged:
            lines = str(start) if start == end else f"{start}-{end}"
            suffix = " (removed)" if removed else ""
            places.append(f"{terminal_text(path)}:{lines}{suffix}")
    return places
