import random
import string
from collections.abc import Iterator
from pathlib import Path

import pytest

from app.chat.exceptions import ChatProviderError
from app.chat.models import ChatPrompt, ChatResponse
from app.chat.providers import ChatProvider
from app.citations.models import ClaimStatus, UnverifiedReason
from app.core.tokens import count_tokens
from app.review.diff import DiffLine, FileDiff, Hunk
from app.review.opinion import reviewer as reviewer_module
from app.review.opinion.change import build_change, versions
from app.review.opinion.model_choice import ReviewModel
from app.review.opinion.models import (
    Change,
    LeftOut,
    LeftOutReason,
    Opinion,
    Progress,
    SecondLook,
)
from app.review.opinion.prompts import first_request, second_request
from app.review.opinion.reviewer import OpinionReviewer, review_staged_opinion
from tests.review.conftest import git


class FakeProvider(ChatProvider):
    """Returns scripted answers in order and records every prompt it gets."""

    def __init__(self, kind: str, answers: list[str | Exception], log: list[tuple[str, ChatPrompt]]):
        self.kind = kind
        self.answers = answers
        self.log = log

    def generate(self, prompt: ChatPrompt) -> ChatResponse:
        self.log.append((self.kind, prompt))
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return ChatResponse(content=answer)

    def stream(self, prompt: ChatPrompt):  # type: ignore[no-untyped-def]
        raise AssertionError("the reviewer never streams")


class Setup:
    def __init__(self, first: list[str | Exception], second: list[str | Exception] | None = None):
        self.log: list[tuple[str, ChatPrompt]] = []
        self.model = ReviewModel(
            name="fake-model",
            runs_on="this machine",
            first_look=lambda: FakeProvider("first", first, self.log),
            second_look=lambda: FakeProvider("second", second if second is not None else [], self.log),
        )

    def kinds(self) -> list[str]:
        return [kind for kind, _ in self.log]


def _noisy(salt: int, count: int) -> list[str]:
    """Lines of short random words: not masked, and about 40 tokens each."""

    rng = random.Random(salt)
    return [
        " ".join("".join(rng.choices(string.ascii_lowercase, k=4)) for _ in range(16))
        for _ in range(count)
    ]


def _new_file(path: str, salt: int, count: int = 80) -> FileDiff:
    lines = tuple(DiffLine("added", n + 1, text) for n, text in enumerate(_noisy(salt, count)))
    return FileDiff(path, None, (Hunk(lines),), False, False, False, is_new=True)


def _edit(path: str, old: str, new: str, number: int) -> Hunk:
    return Hunk(
        (
            DiffLine("context", number - 1, "before_context"),
            DiffLine("removed", number, old),
            DiffLine("added", number, new),
            DiffLine("context", number + 1, "after_context"),
        )
    )


def _three_parts() -> Change:
    change = build_change([_new_file("a.py", 1), _new_file("b.py", 2), _new_file("c.py", 3)])
    assert len(change.parts) == 3
    return change


def _first(change: Change, part: int) -> str:
    """The first label of a part."""

    return change.parts[part].labels[0]


def _single() -> Change:
    file = FileDiff("a.py", None, (_edit("a.py", "x = 1", "x = 2", 5),), False, False, False)
    change = build_change([file])
    assert [p.labels for p in change.parts] == [["E1"]]
    return change


def _answer(*problems: tuple[str, str], changes: tuple[str, ...] = ()) -> str:
    lines = ["BEHAVIOUR", *changes, "", "PROBLEMS"]
    if not problems:
        lines.append("NO PROBLEMS")
    for text, fails in problems:
        lines += [f"PROBLEM: {text}", f"FAILS WHEN: {fails}"]
    return "\n".join(lines)


def _run(
    change: Change, setup: Setup, changed: set[str] | None = None
) -> tuple[list[Progress], Opinion]:
    items = list(OpinionReviewer(setup.model).review(change, lambda: changed or set()))
    opinion = items.pop()
    assert isinstance(opinion, Opinion)
    assert all(isinstance(item, Progress) for item in items)
    return [i for i in items if isinstance(i, Progress)], opinion


def _verdict(word: str) -> str:
    return f"The line decides it.\nVERDICT: {word}"


def test_one_part_makes_one_first_request_and_yields_the_opinion_last() -> None:
    change = _single()
    setup = Setup([_answer(changes=("- [E1] Before: a. Now: b.",))])

    progress, opinion = _run(change, setup)

    assert setup.kinds() == ["first"]
    assert progress == [Progress(step="reading", number=1, total=1)]
    assert opinion.model == "fake-model"
    assert opinion.runs_on == "this machine"
    assert [(c.text, c.labels, c.status) for c in opinion.changes] == [
        ("Before: a. Now: b.", ["E1"], ClaimStatus.CITED)
    ]
    assert opinion.problems == []
    assert opinion.files == ["a.py"]
    assert opinion.seconds >= 0


def test_three_parts_are_asked_in_order_one_request_each() -> None:
    change = _three_parts()
    setup = Setup([_answer(), _answer(), _answer()])

    progress, _ = _run(change, setup)

    assert setup.log == [("first", first_request(part)) for part in change.parts]
    assert progress == [Progress(step="reading", number=n, total=3) for n in (1, 2, 3)]


def test_progress_comes_before_the_request_and_closing_early_asks_nothing_more() -> None:
    setup = Setup([_answer(), _answer(), _answer()])
    steps = OpinionReviewer(setup.model).review(_three_parts(), lambda: set())

    assert next(steps) == Progress(step="reading", number=1, total=3)
    assert setup.log == []
    assert next(steps) == Progress(step="reading", number=2, total=3)
    assert len(setup.log) == 1
    steps.close()

    assert len(setup.log) == 1


def test_a_problem_citing_a_shown_label_is_cited() -> None:
    setup = Setup([_answer(("It breaks the lookup [E1]", "x is empty"))], [_verdict("CONFIRMED")])

    _, opinion = _run(_single(), setup, changed=set())

    assert opinion.problems[0].status is ClaimStatus.CITED
    assert opinion.problems[0].reason is None
    assert opinion.problems[0].fails_when == "x is empty"


@pytest.mark.parametrize(
    ("claim", "reason"),
    [
        ("It breaks the lookup", UnverifiedReason.MISSING),
        ("It breaks [E1, E2, E3, E4]", UnverifiedReason.TOO_BROAD),
        ("It breaks [E1] and [E9]", UnverifiedReason.UNKNOWN),
    ],
)
def test_citation_reasons(claim: str, reason: UnverifiedReason) -> None:
    change = build_change(
        [
            FileDiff(
                "a.py",
                None,
                tuple(_edit("a.py", f"x = {n}", f"x = {n + 1}", 10 + n * 40) for n in range(4)),
                False,
                False,
                False,
            )
        ]
    )
    assert change.parts[0].labels == ["E1", "E2", "E3", "E4"]
    setup = Setup([_answer((claim, "x is empty"))], [_verdict("CONFIRMED")])

    _, opinion = _run(change, setup)

    assert opinion.problems[0].status is ClaimStatus.UNVERIFIED
    assert opinion.problems[0].reason is reason


def test_a_label_of_another_part_is_unknown() -> None:
    change = _three_parts()
    claim = f"It breaks [{_first(change, 1)}]"
    setup = Setup([_answer((claim, "x")), _answer(), _answer()], [_verdict("CONFIRMED")])

    _, opinion = _run(change, setup)

    assert opinion.problems[0].reason is UnverifiedReason.UNKNOWN


def test_a_file_that_changed_since_it_was_read_makes_its_lines_stale() -> None:
    answer = _answer(
        ("It breaks [E1]", "x"), changes=("- [E1] Before: a. Now: b.", "- [E1] Before: c. Now: d.")
    )
    setup = Setup([answer], [_verdict("CONFIRMED")])

    _, opinion = _run(_single(), setup, changed={"a.py"})

    assert {c.reason for c in opinion.changes} == {UnverifiedReason.STALE}
    assert opinion.problems[0].reason is UnverifiedReason.STALE
    assert opinion.problems[0].status is ClaimStatus.UNVERIFIED


def test_changed_is_asked_after_the_last_request() -> None:
    setup = Setup([_answer(("It breaks [E1]", "x"))], [_verdict("CONFIRMED")])

    def changed() -> set[str]:
        assert setup.kinds() == ["first", "second"]
        return set()

    list(OpinionReviewer(setup.model).review(_single(), changed))


def test_second_look_results_and_the_two_versions_in_the_request() -> None:
    change = _single()
    claim = "It breaks the update [E1]"
    setup = Setup([_answer((claim, "x is empty"))], [_verdict("CONFIRMED")])

    progress, opinion = _run(change, setup)

    before, after = versions(change, ["E1"])
    assert setup.log[1] == ("second", second_request(before, after, claim, "x is empty"))
    assert progress[-1] == Progress(step="checking", number=1, total=1)
    problem = opinion.problems[0]
    assert problem.second_look is SecondLook.CONFIRMED
    assert problem.explanation == "The line decides it."
    assert problem.text == "It breaks the update"


def test_a_rejected_problem_is_kept_with_its_reason() -> None:
    setup = Setup([_answer(("It breaks [E1]", "x"))], [_verdict("REJECTED")])

    _, opinion = _run(_single(), setup)

    assert opinion.problems[0].second_look is SecondLook.REJECTED


def test_a_missing_verdict_is_not_checked() -> None:
    setup = Setup([_answer(("It breaks [E1]", "x"))], ["I cannot tell."])

    _, opinion = _run(_single(), setup)

    assert opinion.problems[0].second_look is SecondLook.NOT_CHECKED


def test_second_looks_go_round_the_parts_and_stop_at_six() -> None:
    change = _three_parts()
    answers = [
        _answer(*[(f"Part {p} problem {n} [{_first(change, p - 1)}]", "x") for n in (1, 2, 3)])
        for p in (1, 2, 3)
    ]
    setup = Setup(answers, [_verdict("CONFIRMED")] * 6)

    progress, opinion = _run(change, setup)

    assert setup.kinds() == ["first"] * 3 + ["second"] * 6
    asked = [prompt.messages[1].content for kind, prompt in setup.log if kind == "second"]
    order = [(content.split("CLAIM: ")[1].splitlines()[0]) for content in asked]
    assert order == [
        "Part 1 problem 1",
        "Part 2 problem 1",
        "Part 3 problem 1",
        "Part 1 problem 2",
        "Part 2 problem 2",
        "Part 3 problem 2",
    ]
    assert [p for p in progress if p.step == "checking"] == [
        Progress(step="checking", number=n, total=6) for n in range(1, 7)
    ]
    looks = {p.text: p.second_look for p in opinion.problems}
    assert looks["Part 1 problem 3"] is SecondLook.NOT_CHECKED
    assert looks["Part 2 problem 3"] is SecondLook.NOT_CHECKED
    assert looks["Part 3 problem 3"] is SecondLook.NOT_CHECKED
    assert sum(p.second_look is SecondLook.CONFIRMED for p in opinion.problems) == 6


def test_the_total_of_checks_is_the_number_of_problems_when_there_are_few() -> None:
    setup = Setup([_answer(("A [E1]", "x"), ("B [E1]", "y"))], [_verdict("CONFIRMED")] * 2)

    progress, _ = _run(_single(), setup)

    assert [p for p in progress if p.step == "checking"] == [
        Progress(step="checking", number=1, total=2),
        Progress(step="checking", number=2, total=2),
    ]


def test_an_unreadable_answer_is_asked_for_once_more() -> None:
    change = _single()
    setup = Setup(["I think it looks fine.", _answer(changes=("- [E1] Before: a. Now: b.",))])

    progress, opinion = _run(change, setup)

    assert setup.kinds() == ["first", "first"]
    assert setup.log[0] == setup.log[1]
    assert len(progress) == 2
    assert len(opinion.changes) == 1
    assert opinion.left_out == []


def test_a_part_unreadable_twice_leaves_its_files_out() -> None:
    change = _three_parts()
    setup = Setup([_answer(), "nothing useful", "still nothing", _answer()])

    _, opinion = _run(change, setup)

    assert setup.kinds() == ["first"] * 4
    assert opinion.files == ["a.py", "c.py"]
    assert opinion.left_out == [LeftOut(path="b.py", reason=LeftOutReason.UNREADABLE)]


def test_a_part_still_unreadable_after_the_second_try_keeps_its_changes() -> None:
    change = _single()
    cut_off = "BEHAVIOUR\n- [E1] Before: a. Now: b."
    setup = Setup([cut_off, cut_off])

    _, opinion = _run(change, setup)

    assert [(c.text, c.labels) for c in opinion.changes] == [("Before: a. Now: b.", ["E1"])]
    assert opinion.problems == []
    assert opinion.files == []
    assert opinion.left_out == [LeftOut(path="a.py", reason=LeftOutReason.UNREADABLE)]


def test_a_file_shown_by_another_part_is_not_left_out() -> None:
    change = build_change([_new_file("big.py", 1, count=250)])
    assert len(change.parts) > 1
    setup = Setup([_answer(), "no", "no", _answer()])

    _, opinion = _run(change, setup)

    assert opinion.files == ["big.py"]
    assert opinion.left_out == []


def test_left_out_of_the_change_is_kept() -> None:
    change = _single()
    change.left_out.append(LeftOut(path="x.lock", reason=LeftOutReason.LOCK))
    setup = Setup([_answer()])

    _, opinion = _run(change, setup)

    assert opinion.left_out == [LeftOut(path="x.lock", reason=LeftOutReason.LOCK)]


def test_no_thinking_support_leaves_this_and_later_problems_not_checked() -> None:
    error = ChatProviderError("Ollama says: model x does not support thinking")
    setup = Setup([_answer(("A [E1]", "x"), ("B [E1]", "y"))], [error])

    _, opinion = _run(_single(), setup)

    assert setup.kinds() == ["first", "second"]
    assert [p.second_look for p in opinion.problems] == [SecondLook.NOT_CHECKED] * 2


def test_another_provider_error_is_raised() -> None:
    setup = Setup([_answer(("A [E1]", "x"))], [ChatProviderError("connection refused")])

    with pytest.raises(ChatProviderError, match="connection refused"):
        _run(_single(), setup)


def test_an_error_in_the_first_look_is_raised() -> None:
    setup = Setup([ChatProviderError("boom")])

    with pytest.raises(ChatProviderError):
        _run(_single(), setup)


def test_an_empty_change_makes_no_request_and_builds_no_provider() -> None:
    def refuse() -> ChatProvider:
        raise AssertionError("no provider may be built")

    model = ReviewModel(name="m", runs_on="this machine", first_look=refuse, second_look=refuse)
    change = build_change([], [LeftOut(path="x.lock", reason=LeftOutReason.LOCK)])

    items = list(OpinionReviewer(model).review(change, lambda: set()))

    assert len(items) == 1
    opinion = items[0]
    assert isinstance(opinion, Opinion)
    assert opinion.changes == [] and opinion.problems == []
    assert opinion.left_out == [LeftOut(path="x.lock", reason=LeftOutReason.LOCK)]


def test_excerpts_hold_only_the_cited_labels() -> None:
    change = _three_parts()
    label = _first(change, 1)
    setup = Setup(
        [_answer(), _answer(changes=(f"- [{label}] Before: a. Now: b.",)), _answer()]
    )

    _, opinion = _run(change, setup)

    assert list(opinion.excerpts) == [label]
    assert opinion.excerpts[label] == change.excerpts[label]


def test_requests_hold_only_instructions_parts_versions_and_the_claim() -> None:
    change = _single()
    setup = Setup([_answer(("It breaks [E1]", "x is empty"))], [_verdict("CONFIRMED")])

    _run(change, setup)

    first, second = (prompt for _, prompt in setup.log)
    assert [m.content for m in first.messages][1] == change.parts[0].text
    before, after = versions(change, ["E1"])
    assert second == second_request(before, after, "It breaks", "x is empty")


def test_a_problem_naming_no_shown_label_is_checked_against_the_whole_part() -> None:
    change = _single()
    setup = Setup([_answer(("It breaks the update", "x"))], [_verdict("CONFIRMED")])

    _run(change, setup)

    before, after = versions(change, change.parts[0].labels)
    assert setup.log[1][1] == second_request(before, after, "It breaks the update", "x")


def _two_hunks() -> Change:
    file = FileDiff(
        "a.py",
        None,
        (
            _edit("a.py", "first_old " * 40, "first_new " * 40, 10),
            _edit("a.py", "second_old " * 40, "second_new " * 40, 200),
        ),
        False,
        False,
        False,
    )
    change = build_change([file])
    assert change.parts[0].labels == ["E1", "E2"]
    return change


def _second_content(setup: Setup) -> str:
    return setup.log[1][1].messages[1].content


def test_long_versions_use_only_the_first_cited_label(monkeypatch: pytest.MonkeyPatch) -> None:
    change = _two_hunks()
    both = sum(count_tokens(t) for t in versions(change, ["E1", "E2"]))
    one = sum(count_tokens(t) for t in versions(change, ["E2"]))
    monkeypatch.setattr(reviewer_module, "MAX_VERSION_TOKENS", (both + one) // 2)
    setup = Setup([_answer(("It breaks [E2] and [E1]", "x"))], [_verdict("CONFIRMED")])

    _run(change, setup)

    content = _second_content(setup)
    assert "second_old" in content
    assert "first_old" not in content
    assert "(cut)" not in content


def test_versions_still_too_long_are_cut_at_a_line_break(monkeypatch: pytest.MonkeyPatch) -> None:
    change = _two_hunks()
    monkeypatch.setattr(reviewer_module, "MAX_VERSION_TOKENS", 40)
    setup = Setup([_answer(("It breaks [E1]", "x"))], [_verdict("CONFIRMED")])

    _run(change, setup)

    content = _second_content(setup)
    assert content.count("(cut)") == 2
    full = "\n".join(versions(change, ["E1"]))
    assert count_tokens(content) < count_tokens(full)


def test_the_real_limit_is_5000_tokens() -> None:
    assert reviewer_module.MAX_VERSION_TOKENS == 5000
    assert reviewer_module.MAX_SECOND_LOOKS == 6
    assert reviewer_module.MAX_LABELS_PER_LINE == 3


def test_review_staged_opinion_reads_the_index_and_notices_changes(repo: Path) -> None:
    (repo / "a.py").write_text("x = 1\n" * 30, encoding="utf-8")
    git(repo, "add", "a.py")
    git(repo, "commit", "-q", "-m", "base")
    (repo / "a.py").write_text("x = 2\n" + "x = 1\n" * 29, encoding="utf-8")
    git(repo, "add", "a.py")

    setup = Setup([_answer(changes=("- [E1] Before: x was 1. Now: x is 2.",))])
    steps: Iterator[Progress | Opinion] = review_staged_opinion(repo, setup.model)
    first = next(steps)
    # Staging something else before the answers are judged marks the file stale.
    (repo / "a.py").write_text("x = 3\n" + "x = 1\n" * 29, encoding="utf-8")
    git(repo, "add", "a.py")
    rest = list(steps)

    assert first == Progress(step="reading", number=1, total=1)
    opinion = rest[-1]
    assert isinstance(opinion, Opinion)
    assert opinion.files == ["a.py"]
    assert opinion.changes[0].reason is UnverifiedReason.STALE


def _four_hunks() -> Change:
    change = build_change(
        [
            FileDiff(
                "a.py",
                None,
                tuple(_edit("a.py", f"x = {n}", f"x = {n + 1}", 10 + n * 40) for n in range(4)),
                False,
                False,
                False,
            )
        ]
    )
    assert change.parts[0].labels == ["E1", "E2", "E3", "E4"]
    return change


_UNCITED_AND_CITED = "\n".join(
    [
        "BEHAVIOUR",
        "- [E1] Before: a. Now: b.",
        "- [E9] Before: c. Now: d.",
        "",
        "PROBLEMS",
        "PROBLEM: It breaks [E3, E4, E1, E2]",
        "FAILS WHEN: x",
        "PROBLEM: It also breaks [E3] and [E9]",
        "FAILS WHEN: y",
        "PROBLEM: It loses data [E2]",
        "FAILS WHEN: z",
    ]
)


def test_excerpts_hold_only_lines_that_are_cited() -> None:
    setup = Setup([_UNCITED_AND_CITED], [_verdict("CONFIRMED")] * 3)

    _, opinion = _run(_four_hunks(), setup)

    # E3 and E4 are named only by lines that point at nothing in particular.
    assert list(opinion.excerpts) == ["E1", "E2"]


def test_a_stale_line_keeps_its_excerpt_and_a_line_without_a_reason_to_show_does_not() -> None:
    setup = Setup([_UNCITED_AND_CITED], [_verdict("CONFIRMED")] * 3)

    _, opinion = _run(_four_hunks(), setup, changed={"a.py"})

    assert opinion.problems[2].reason is UnverifiedReason.STALE
    assert list(opinion.excerpts) == ["E1", "E2"]


def test_a_problem_citing_its_own_part_and_another_sends_only_its_own_code() -> None:
    change = _three_parts()
    own, other = _first(change, 1), _first(change, 0)
    setup = Setup(
        [_answer(), _answer((f"It breaks [{own}] and [{other}]", "x")), _answer()],
        [_verdict("CONFIRMED")],
    )

    _, opinion = _run(change, setup)

    sent = "\n".join(message.content for message in setup.log[-1][1].messages)
    assert change.excerpts[own].text.splitlines()[1][1:] in sent
    assert change.excerpts[other].text.splitlines()[1][1:] not in sent
    assert opinion.problems[0].reason is UnverifiedReason.UNKNOWN


def _large_new_file(count: int) -> Change:
    lines = tuple(
        DiffLine("added", n, f"value_{n} = compute_value({n}, factor={n * 7})  # line {n}")
        for n in range(1, count + 1)
    )
    return build_change([FileDiff("big.py", None, (Hunk(lines),), False, False, False, is_new=True)])


def test_the_second_look_sees_the_lines_a_problem_cites_in_a_large_new_file() -> None:
    change = _large_new_file(1200)
    label = change.parts[-1].labels[-1]
    cited = change.excerpts[label]
    assert (cited.start_line, cited.end_line) == (1189, 1200)
    setup = Setup(
        ["BEHAVIOUR\n\nPROBLEMS\nNO PROBLEMS"] * (len(change.parts) - 1) + [_answer((f"It breaks [{label}]", "x"))],
        [_verdict("CONFIRMED")],
    )

    _run(change, setup)

    second = [prompt for kind, prompt in setup.log if kind == "second"]
    assert len(second) == 1
    content = second[0].messages[1].content
    for number in range(1189, 1201):
        assert f"value_{number} = compute_value({number}," in content
    assert count_tokens(content) <= reviewer_module.MAX_VERSION_TOKENS + 400
    assert "value_1 = " not in content


def test_the_window_around_a_cited_excerpt_keeps_the_cited_new_lines_of_a_rewrite() -> None:
    old = tuple(DiffLine("removed", n, f"old_{n} = {n}  # " + "w" * 60) for n in range(1, 401))
    new = tuple(DiffLine("added", n, f"new_{n} = {n}  # " + "w" * 60) for n in range(1, 401))
    change = build_change([FileDiff("big.py", None, (Hunk(old + new),), False, False, False)])
    with_new_lines = [x for x in change.excerpts if change.excerpts[x].start_line is not None]
    label = with_new_lines[len(with_new_lines) // 2]
    cited = change.excerpts[label]
    part = next(p for p in change.parts if label in p.labels)

    before, after = reviewer_module._versions(change, part, [label])

    assert cited.start_line is not None
    assert f"new_{cited.start_line} = " in after
    assert f"new_{cited.end_line} = " in after
    assert "old_1 = " not in before
