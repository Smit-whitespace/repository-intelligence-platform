import json
import time
from pathlib import Path

import pytest

from app.review.opinion.parse import RawProblem, parse_review, parse_verdict

# Real answers of the 8B model, copied as they are from the spike run.
ANSWERS: dict[str, str] = json.loads((Path(__file__).parent / "spike_answers.json").read_text("utf-8"))


def _labels(lines: list) -> list[list[str]]:
    return [line.labels for line in lines]


def test_real_answer_with_six_changes_and_one_problem() -> None:
    review = parse_review(ANSWERS["87defb7-bug"])

    assert review.readable
    assert _labels(review.changes) == [["E1"], ["E2"], ["E3"], ["E4"], ["E5"], ["E6"]]
    assert review.changes[0].text.startswith("The old code sorted groups by the start line")
    assert len(review.problems) == 1
    problem = review.problems[0]
    assert problem.labels == ["E3"]
    assert problem.text.startswith("The code no longer checks if adding a group's content")
    assert problem.text.endswith("exceeding the token limit")
    assert problem.fails_when.startswith("A group's content, when added to the context")


def test_real_answer_with_labels_inside_the_sentence() -> None:
    review = parse_review(ANSWERS["87defb7-clean"])

    assert _labels(review.changes) == [["E1"], ["E2"], ["E3"], ["E4"], ["E5"], ["E6"]]
    assert all("[E" not in line.text for line in review.changes)
    assert "previously sorted groups by relevance score" in review.changes[0].text
    assert review.problems[0].labels == ["E5"]
    assert review.problems[0].fails_when.startswith("When a group is excluded")


def test_real_answer_with_one_change() -> None:
    review = parse_review(ANSWERS["3a9f03f-bug"])

    assert _labels(review.changes) == [["E2"]]
    assert [p.labels for p in review.problems] == [["E2"]]
    assert "`:` or `..`" in review.problems[0].text


def test_real_answer_whose_labels_are_followed_by_a_colon() -> None:
    review = parse_review(ANSWERS["a15423e-clean"])

    assert _labels(review.changes) == [["E1"], ["E4"], ["E5"]]
    assert review.changes[0].text.startswith("The old code imported")
    assert review.problems[0].labels == ["E5"]


def test_real_answer_with_changes_listed_out_of_order() -> None:
    review = parse_review(ANSWERS["0ee9f41-bug"])

    assert _labels(review.changes) == [["E2"], ["E1"]]
    assert review.problems[0].labels == ["E2"]
    assert review.problems[0].fails_when.startswith("When navigating to a new route")


def test_real_answer_whose_label_is_followed_by_a_full_stop() -> None:
    review = parse_review(ANSWERS["14bbe8c-clean"])

    assert _labels(review.changes) == [["E1"], ["E5"], ["E8"], ["E13"]]
    problem = review.problems[0]
    assert problem.labels == ["E1"]
    assert problem.text.endswith("is calculated.")
    assert problem.fails_when.startswith("A developer interprets")


@pytest.mark.parametrize("key", sorted(ANSWERS))
def test_every_real_answer_is_readable_and_has_no_labels_left_in_its_text(key: str) -> None:
    review = parse_review(ANSWERS[key])

    assert review.readable
    for item in [*review.changes, *review.problems]:
        assert item.labels
        assert "[E" not in item.text


@pytest.mark.parametrize(
    "heading", ["BEHAVIOUR", "behaviour", "# Behaviour", "## BEHAVIOUR:", "**Behaviour**", "**Behaviour:**", "Behaviour:"]
)
def test_behaviour_heading_in_any_form(heading: str) -> None:
    review = parse_review(f"{heading}\n- [E1] Before: a. Now: b.\n\nPROBLEMS\nNO PROBLEMS")

    assert [line.text for line in review.changes] == ["Before: a. Now: b."]


@pytest.mark.parametrize("marker", ["-", "*", "1.", "2)", "  -"])
def test_bullet_in_any_form(marker: str) -> None:
    review = parse_review(f"BEHAVIOUR\n{marker} [E2] Before: a. Now: b.\n")

    assert _labels(review.changes) == [["E2"]]
    assert review.changes[0].text == "Before: a. Now: b."


def test_labels_anywhere_in_the_line() -> None:
    review = parse_review("BEHAVIOUR\n- In [E4] the code changed [E5].\n- [E1] first\n- last [E2]")

    assert _labels(review.changes) == [["E4", "E5"], ["E1"], ["E2"]]


def test_a_list_of_labels_and_a_range_count_as_all_their_labels() -> None:
    review = parse_review("BEHAVIOUR\n- [E1, E2] one\n- [E3-E5] two\n- [E7, E8] and [E7] three")

    assert _labels(review.changes) == [["E1", "E2"], ["E3", "E4", "E5"], ["E7", "E8"]]
    assert [line.text for line in review.changes] == ["one", "two", "and three"]


def test_problem_and_fails_when_on_one_line() -> None:
    review = parse_review("PROBLEMS\nPROBLEM: it crashes [E1] FAILS WHEN: the list is empty")

    assert review.problems == [RawProblem("it crashes", ["E1"], "the list is empty")]


def test_fails_when_on_the_next_line_in_any_case_and_with_markup() -> None:
    review = parse_review("PROBLEMS\n**PROBLEM:** it crashes [E1]\n**Fails when:** the list is empty")

    assert review.problems == [RawProblem("it crashes", ["E1"], "the list is empty")]


def test_a_problem_text_spanning_two_lines_is_joined_with_a_space() -> None:
    review = parse_review("PROBLEM: it crashes\nwhen it runs [E3]\nFAILS WHEN: the list is empty")

    assert review.problems == [RawProblem("it crashes when it runs", ["E3"], "the list is empty")]


def test_numbered_problems() -> None:
    review = parse_review("PROBLEMS\n1. PROBLEM: one [E1]\nFAILS WHEN: a\n2. PROBLEM: two [E2]\nFAILS WHEN: b")

    assert [(p.text, p.fails_when) for p in review.problems] == [("one", "a"), ("two", "b")]


def test_identical_lines_count_once() -> None:
    answer = "BEHAVIOUR\n" + "- [E1] same\n" * 5 + "PROBLEMS\n" + "PROBLEM: bad [E1]\nFAILS WHEN: always\n" * 4

    review = parse_review(answer)

    assert len(review.changes) == 1
    assert len(review.problems) == 1


def test_at_most_three_problems() -> None:
    answer = "".join(f"PROBLEM: p{n} [E{n}]\nFAILS WHEN: w{n}\n" for n in range(1, 8))

    review = parse_review(answer)

    assert [p.text for p in review.problems] == ["p1", "p2", "p3"]


@pytest.mark.parametrize("text", ["NO PROBLEMS", "no problems", "No Problems.", "**NO PROBLEMS**", "PROBLEMS\nNo problems"])
def test_no_problems_in_any_case_is_readable(text: str) -> None:
    review = parse_review(text)

    assert review.readable
    assert review.changes == []
    assert review.problems == []


def test_a_cut_off_last_problem_is_kept_without_its_fails_when() -> None:
    review = parse_review("PROBLEMS\nPROBLEM: it crashes [E1]\nFAILS WHEN: a\nPROBLEM: it also loses data [E2]")

    assert review.problems[1] == RawProblem("it also loses data", ["E2"], "")
    assert review.readable


def test_changes_alone_are_not_readable_but_are_kept() -> None:
    review = parse_review("BEHAVIOUR\n- [E1] Before: a. Now: b.")

    assert not review.readable
    assert _labels(review.changes) == [["E1"]]


def test_changes_and_a_problems_section_nobody_could_read_are_not_readable() -> None:
    review = parse_review("BEHAVIOUR\n- [E1] a\nPROBLEMS\n??? (garbled)")

    assert not review.readable
    assert _labels(review.changes) == [["E1"]]


@pytest.mark.parametrize(
    "answer",
    [
        "",
        "   \n\n",
        "I'm sorry, but I can't help with that request.",
        "I cannot review this change.",
        "[the answer repeated itself and was stopped]",
        "BEHAVIOUR\nPROBLEMS\n",
    ],
)
def test_empty_refusal_and_repetition_note_are_not_readable(answer: str) -> None:
    review = parse_review(answer)

    assert not review.readable
    assert review.changes == []
    assert review.problems == []


def test_a_bullet_without_a_heading_is_not_taken_for_a_change() -> None:
    assert not parse_review("- I can't do that").readable


@pytest.mark.parametrize(
    "answer",
    [
        "a" * 16_000,
        " " * 16_000,
        "-" * 16_000,
        "- " * 8_000,
        "[" * 16_000,
        "[E1" + ", E1" * 4_000,
        "*" * 16_000,
        "#" * 16_000,
        "PROBLEM:" * 2_000,
        "FAILS WHEN:" * 1_500,
        "fails " * 2_500,
        "PROBLEM: " + " " * 16_000 + "x",
        "BEHAVIOUR\n" + "- [E1] " * 2_000,
        "[E1]" * 4_000,
        "`[E1]`" * 2_000,
        "1." * 8_000,
        "\n" * 16_000,
    ],
)
def test_parse_review_stays_fast_on_odd_input(answer: str) -> None:
    start = time.perf_counter()
    parse_review(answer)
    parse_verdict(answer)

    assert time.perf_counter() - start < 1.0


def test_verdict_confirmed() -> None:
    assert parse_verdict("The check on line 4 is gone.\nVERDICT: CONFIRMED") == (True, "The check on line 4 is gone.")


def test_verdict_rejected_in_any_case_and_markup() -> None:
    confirmed, explanation = parse_verdict("It was already like that.\n**Verdict: rejected**\n")

    assert confirmed is False
    assert explanation == "It was already like that."


def test_verdict_missing_is_none_and_keeps_the_text() -> None:
    assert parse_verdict("  Not sure about this.  ") == (None, "Not sure about this.")


def test_verdict_empty_answer() -> None:
    assert parse_verdict("") == (None, "")


def test_last_verdict_wins() -> None:
    confirmed, _ = parse_verdict("VERDICT: CONFIRMED\nOn second thought.\nVERDICT: REJECTED")

    assert confirmed is False


def test_a_verdict_naming_both_words_is_not_a_verdict() -> None:
    assert parse_verdict("VERDICT: CONFIRMED or REJECTED")[0] is None
