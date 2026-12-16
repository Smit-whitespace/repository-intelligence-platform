"""Ask the model about a staged change, check what it reports, and judge the citations.

The first look reads each part of the change and lists what changed and what looks
wrong. Each reported problem then gets a second look: the code before and after,
and nothing else, with the claim. Last, every line is judged for its citations.
This module never imports a provider implementation: it only calls the two
factories of ``ReviewModel``.
"""

import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path

from app.chat.exceptions import ChatProviderError
from app.chat.providers import ChatProvider
from app.citations.models import ClaimStatus, UnverifiedReason
from app.core.tokens import count_tokens
from app.review.opinion.change import changed_since, read_staged_change, versions
from app.review.opinion.model_choice import ReviewModel
from app.review.opinion.models import (
    Change,
    ChangeExcerpt,
    ChangePart,
    LeftOut,
    LeftOutReason,
    Opinion,
    OpinionLine,
    Problem,
    Progress,
    SecondLook,
)
from app.review.opinion.parse import RawProblem, RawReview, parse_review, parse_verdict
from app.review.opinion.prompts import first_request, second_request

MAX_SECOND_LOOKS = 6
"""Each second look is a slow request with thinking, so a review stops at six."""

MAX_LABELS_PER_LINE = 3
"""A line citing more than this points at no particular code."""

MAX_VERSION_TOKENS = 5000
"""Before and after together; more would crowd out the model's answer."""

_MAX_WINDOW_MARGIN = 400
"""Most lines shown above and below a cited excerpt in a large hunk."""

_NO_THINKING = "does not support thinking"


@dataclass
class _Found:
    """What one part gave: its lines, its problems, and whether it could be read."""

    part: ChangePart
    changes: list[tuple[str, list[str]]]
    problems: list[RawProblem]
    readable: bool


@dataclass
class _Checked:
    second_look: SecondLook
    explanation: str


class OpinionReviewer:
    def __init__(self, model: ReviewModel) -> None:
        self._model = model

    def review(
        self, change: Change, changed: Callable[[], set[str]]
    ) -> Iterator[Progress | Opinion]:
        """Progress before each request, then the opinion last.

        ``changed`` is asked once, after the last request, for the paths whose
        staged diff is no longer the one that was read.
        """

        started = time.monotonic()
        if not change.parts:
            yield self._opinion(change, [], set(), started)
            return

        first = self._model.first_look()
        found: list[_Found] = []
        total_parts = len(change.parts)
        for number, part in enumerate(change.parts, start=1):
            answer = RawReview([], [], readable=False)
            for _ in range(2):
                yield Progress(step="reading", number=number, total=total_parts)
                answer = parse_review(first.generate(first_request(part)).content)
                if answer.readable:
                    break
            found.append(
                _Found(
                    part,
                    [(line.text, line.labels) for line in answer.changes],
                    answer.problems,
                    answer.readable,
                )
            )

        queue = _second_look_order(found)
        checked: dict[tuple[int, int], _Checked] = {}
        second: ChatProvider | None = None
        for number, (part_index, problem_index) in enumerate(queue, start=1):
            yield Progress(step="checking", number=number, total=len(queue))
            part = found[part_index].part
            problem = found[part_index].problems[problem_index]
            try:
                if second is None:
                    second = self._model.second_look()
                before, after = _versions(change, part, problem.labels)
                answer_text = second.generate(
                    second_request(before, after, problem.text, problem.fails_when)
                ).content
            except ChatProviderError as error:
                if _NO_THINKING not in str(error):
                    raise
                break
            verdict, explanation = parse_verdict(answer_text)
            if verdict is None:
                checked[(part_index, problem_index)] = _Checked(SecondLook.NOT_CHECKED, explanation)
            else:
                look = SecondLook.CONFIRMED if verdict else SecondLook.REJECTED
                checked[(part_index, problem_index)] = _Checked(look, explanation)

        yield self._opinion(change, found, set(changed()), started, checked)

    def _opinion(
        self,
        change: Change,
        found: list[_Found],
        stale: set[str],
        started: float,
        checked: dict[tuple[int, int], _Checked] | None = None,
    ) -> Opinion:
        checked = checked or {}
        lines: list[OpinionLine] = []
        problems: list[Problem] = []
        for part_index, item in enumerate(found):
            for text, labels in item.changes:
                lines.append(_line(text, labels, item.part, change.excerpts, stale))
            for problem_index, raw in enumerate(item.problems):
                base = _line(raw.text, raw.labels, item.part, change.excerpts, stale)
                result = checked.get(
                    (part_index, problem_index), _Checked(SecondLook.NOT_CHECKED, "")
                )
                problems.append(
                    Problem(
                        **base.model_dump(),
                        fails_when=raw.fails_when,
                        second_look=result.second_look,
                        explanation=result.explanation,
                    )
                )

        # Only a line that points at something shows its code: a cited line, or
        # one that was cited until the file changed. A line with no label, too
        # many, or one the part does not hold points at nothing.
        cited = {
            label
            for line in (*lines, *problems)
            if line.status is ClaimStatus.CITED or line.reason is UnverifiedReason.STALE
            for label in line.labels
        }
        files, left_out = _files_and_left_out(change, found)
        return Opinion(
            model=self._model.name,
            runs_on=self._model.runs_on,
            changes=lines,
            problems=problems,
            excerpts={
                label: excerpt for label, excerpt in change.excerpts.items() if label in cited
            },
            files=files,
            left_out=left_out,
            seconds=time.monotonic() - started,
        )


def review_staged_opinion(repo: Path, model: ReviewModel) -> Iterator[Progress | Opinion]:
    """Read the staged change of ``repo`` and review it."""

    return review_staged_with(repo, lambda: model)


def review_staged_with(
    repo: Path, choose_model: Callable[[], ReviewModel]
) -> Iterator[Progress | Opinion]:
    """Read the staged change of ``repo``, then choose the model and review it.

    With nothing the model can read, no model is chosen, so a configuration
    that cannot name one does not matter.
    """

    change = read_staged_change(repo)
    if not change.parts:
        yield nothing_to_review(change)
        return
    yield from OpinionReviewer(choose_model()).review(change, lambda: changed_since(repo, change))


def nothing_to_review(change: Change) -> Opinion:
    """The opinion for a change with no part to show a model: no model is named."""

    return Opinion(
        model="",
        runs_on="",
        changes=[],
        problems=[],
        excerpts={},
        files=[],
        left_out=list(change.left_out),
        seconds=0.0,
    )


def _second_look_order(found: list[_Found]) -> list[tuple[int, int]]:
    """Every part's first problem, then every part's second, and so on, up to the limit."""

    order: list[tuple[int, int]] = []
    rank = 0
    while len(order) < MAX_SECOND_LOOKS:
        added = False
        for part_index, item in enumerate(found):
            if rank < len(item.problems) and len(order) < MAX_SECOND_LOOKS:
                order.append((part_index, rank))
                added = True
        if not added:
            break
        rank += 1
    return order


def _line(
    text: str,
    labels: list[str],
    part: ChangePart,
    excerpts: dict[str, ChangeExcerpt],
    stale: set[str],
) -> OpinionLine:
    reason = _reason(labels, part, excerpts, stale)
    return OpinionLine(
        text=text,
        labels=labels,
        status=ClaimStatus.CITED if reason is None else ClaimStatus.UNVERIFIED,
        reason=reason,
    )


def _reason(
    labels: list[str],
    part: ChangePart,
    excerpts: dict[str, ChangeExcerpt],
    stale: set[str],
) -> UnverifiedReason | None:
    if not labels:
        return UnverifiedReason.MISSING
    if len(labels) > MAX_LABELS_PER_LINE:
        return UnverifiedReason.TOO_BROAD
    if any(label not in part.labels or label not in excerpts for label in labels):
        return UnverifiedReason.UNKNOWN
    if any(excerpts[label].path in stale for label in labels):
        return UnverifiedReason.STALE
    return None


def _files_and_left_out(change: Change, found: list[_Found]) -> tuple[list[str], list[LeftOut]]:
    """A file only shown in parts that could not be read is left out."""

    def paths(item: _Found) -> set[str]:
        return {
            change.excerpts[label].path for label in item.part.labels if label in change.excerpts
        }

    shown = set().union(*(paths(item) for item in found if item.readable))
    lost = [
        path
        for item in found
        if not item.readable
        for path in sorted(paths(item))
        if path not in shown
    ]
    lost = list(dict.fromkeys(lost))
    left_out = [*change.left_out, *(LeftOut(path=p, reason=LeftOutReason.UNREADABLE) for p in lost)]
    return [path for path in change.files if path not in lost], left_out


def _versions(change: Change, part: ChangePart, cited: list[str]) -> tuple[str, str]:
    """The code the claim is about: the hunks of the labels it names in this part,
    or, when they are too big, the lines around the cited excerpts."""

    named = [label for label in cited if label in part.labels]
    labels = named or part.labels
    before, after = versions(change, labels)
    if _tokens(before, after) <= MAX_VERSION_TOKENS:
        return before, after
    before, after = versions(change, labels[:1])
    if _tokens(before, after) <= MAX_VERSION_TOKENS:
        return before, after
    # The hunk is too big. Show the cited lines and as much around them as
    # fits, never the start of the hunk: a claim about the end of a large new
    # file would otherwise be judged against code that does not contain it.
    for window in (labels, labels[:1]):
        before, after = versions(change, window, 0)
        if _tokens(before, after) <= MAX_VERSION_TOKENS:
            low, high = 0, _MAX_WINDOW_MARGIN
            while low < high:
                middle = (low + high + 1) // 2
                if _tokens(*versions(change, window, middle)) <= MAX_VERSION_TOKENS:
                    low = middle
                else:
                    high = middle - 1
            return versions(change, window, low)
    half = MAX_VERSION_TOKENS // 2
    return _cut(before, half), _cut(after, half)


def _tokens(before: str, after: str) -> int:
    return count_tokens(before) + count_tokens(after)


def _cut(text: str, budget: int) -> str:
    """The most whole lines that fit ``budget`` tokens, then a line saying so."""

    if count_tokens(text) <= budget:
        return text
    lines = text.split("\n")
    low, high = 0, len(lines)
    while low < high:
        middle = (low + high + 1) // 2
        if count_tokens("\n".join(lines[:middle])) <= budget:
            low = middle
        else:
            high = middle - 1
    return "\n".join([*lines[:low], "(cut)"])
