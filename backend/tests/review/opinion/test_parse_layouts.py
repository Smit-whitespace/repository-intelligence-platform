"""Other ways a model lays out its answer: none of them may lose a problem or garble a line."""

import pytest

from app.review.opinion.parse import RawLine, RawProblem, parse_review


def _one(answer: str) -> RawProblem:
    review = parse_review(answer)
    assert review.readable
    assert len(review.problems) == 1, review.problems
    return review.problems[0]


def _texts(lines: list[RawLine]) -> list[str]:
    return [line.text for line in lines]


@pytest.mark.parametrize(
    "answer",
    [
        "PROBLEMS\n- The code drops the check [E1]\n  FAILS WHEN: empty",
        "PROBLEMS\nPROBLEM #1: The code drops the check [E1]\nFAILS WHEN: empty",
        "PROBLEMS\nProblem 1 (high): The code drops the check [E1]\nFAILS WHEN: empty",
        "PROBLEMS\nPROBLEM The code drops the check [E1]\nFAILS WHEN: empty",
        "PROBLEMS: PROBLEM: The code drops the check [E1] FAILS WHEN: empty",
        "PROBLEMS\nThe PROBLEM: The code drops the check [E1]\nFAILS WHEN: empty",
        "PROBLEMS\n**Problem 1:** The code drops the check [E1]\n**Fails when:** empty",
        "PROBLEMS\nPROBLEM : The code drops the check [E1]\nFAILS WHEN : empty",
        "Potential problems:\nPROBLEM: The code drops the check [E1]\nFAILS WHEN - empty",
        "Issues\nPROBLEM: The code drops the check [E1]\nFAILS WHEN empty",
        "PROBLEMS\nHere is the problem:\nPROBLEM: The code drops the check [E1]\nFAILS WHEN: empty",
        "2. PROBLEMS\nPROBLEM: The code drops the check [E1]\nFAILS WHEN: empty",
    ],
)
def test_a_problem_in_any_layout_is_found(answer: str) -> None:
    assert _one(answer) == RawProblem("The code drops the check", ["E1"], "empty")


def test_trailing_prose_after_a_blank_line_is_not_part_of_the_problem() -> None:
    answer = "PROBLEMS\nPROBLEM: x [E1]\nFAILS WHEN: empty\n\nIn summary, this is risky [E2]."

    assert _one(answer) == RawProblem("x", ["E1"], "empty")


def test_a_blank_line_before_fails_when_does_not_end_the_problem() -> None:
    assert _one("PROBLEMS\nPROBLEM: x [E1]\n\nFAILS WHEN: y") == RawProblem("x", ["E1"], "y")


def test_a_bullet_after_a_blank_line_starts_another_problem() -> None:
    review = parse_review("PROBLEMS\nPROBLEM: x [E1]\nFAILS WHEN: a\n\n- y [E2]\n  FAILS WHEN: b")

    assert [p.text for p in review.problems] == ["x", "y"]


def test_a_line_that_starts_with_a_label_is_a_change_without_a_bullet() -> None:
    review = parse_review("BEHAVIOUR\n[E1] Before: a. Now: b.\n[E2] Before: c. Now: d.\nNO PROBLEMS")

    assert [line.labels for line in review.changes] == [["E1"], ["E2"]]


def test_bold_label_leaves_no_asterisks() -> None:
    review = parse_review("## Behaviour\n* **[E1]** Before: a. Now: b.\n1. **[E2]**: Before: c.")

    assert _texts(review.changes) == ["Before: a. Now: b.", "Before: c."]


def test_a_rule_and_the_next_heading_do_not_end_up_in_the_last_change() -> None:
    review = parse_review("BEHAVIOUR\n- [E1] a\n---\nPotential problems:\nNone.")

    assert _texts(review.changes) == ["a"]
    assert review.readable


@pytest.mark.parametrize("heading", ["Potential problems", "Possible problems:", "**Issues**", "ISSUES:"])
def test_other_names_for_the_problems_heading(heading: str) -> None:
    review = parse_review(f"BEHAVIOUR\n- [E1] a\n{heading}\n- x [E1]\n  FAILS WHEN: y")

    assert [p.text for p in review.problems] == ["x"]
    assert _texts(review.changes) == ["a"]


@pytest.mark.parametrize("nothing", ["None", "None.", "none", "No issues", "No issues found."])
def test_nothing_under_the_problems_heading_is_an_explicit_no_problems(nothing: str) -> None:
    review = parse_review(f"BEHAVIOUR\n- [E1] a\nPROBLEMS\n{nothing}")

    assert review.readable
    assert review.problems == []


def test_none_outside_the_problems_section_is_not_an_answer() -> None:
    assert not parse_review("None").readable


def test_an_introduction_to_a_label_is_dropped_with_the_label() -> None:
    review = parse_review("BEHAVIOUR\n- In [E1], the code sorted first.\n- At [E2]: it was removed.")

    assert _texts(review.changes) == ["The code sorted first.", "It was removed."]


def test_in_at_the_start_of_ordinary_text_is_kept() -> None:
    review = parse_review("BEHAVIOUR\n- In the loop it was removed [E1].")

    assert review.changes[0].text == "In the loop it was removed."


def test_problem_in_the_middle_of_prose_after_a_closed_problem_starts_nothing() -> None:
    answer = (
        "PROBLEMS\nPROBLEM: x [E1]\nFAILS WHEN: empty\n\n"
        "The code above has a PROBLEM: it is risky [E2].\n"
        "Another PROBLEM: it is slow [E3]."
    )

    review = parse_review(answer)

    assert [p.text for p in review.problems] == ["x"]


@pytest.mark.parametrize(
    "line",
    ["PROBLEM: y [E2]", "- PROBLEM: y [E2]", "2. PROBLEM: y [E2]", "The PROBLEM: y [E2]", "**PROBLEM:** y [E2]"],
)
def test_problem_at_the_start_after_a_bullet_or_after_the_starts_one(line: str) -> None:
    review = parse_review(f"PROBLEMS\nPROBLEM: x [E1]\nFAILS WHEN: empty\n\n{line}\nFAILS WHEN: b")

    assert [p.text for p in review.problems] == ["x", "y"]
