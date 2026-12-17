"""Tests for finding claims and citation labels in an answer."""

import time

import pytest

from app.citations.claims import labels_in, split_sentences, without_labels


@pytest.mark.parametrize(
    ("text", "labels"),
    [
        ("a [E3].", ["E3"]),
        ("a [E3][E5]", ["E3", "E5"]),
        ("a [E3, E5] b [E3]", ["E3", "E5"]),
        ("a [E3-E5]", ["E3", "E4", "E5"]),
        ("a [E3–E5]", ["E3", "E4", "E5"]),
        ("a [E5-E3]", ["E5", "E3"]),
        ("a `[E07]`", ["E7"]),
        ("E7 (E7) [e7] [E] [E1234]", []),
        # A label inside a code span that holds more than labels is code, not a citation.
        ("`service.py [E1]` runs it", []),
        ("`rows[E1]` and `[E1] x`", []),
        ("`rows[E1]` then [E2]", ["E2"]),
        # A span of only labels is a citation, however many.
        ("a `[E1][E2]`", ["E1", "E2"]),
        ("a `[E1], [E2]`", ["E1", "E2"]),
        ("a ` [E1] [E2] `", ["E1", "E2"]),
    ],
)
def test_labels_in(text: str, labels: list[str]) -> None:
    assert labels_in(text) == labels


@pytest.mark.parametrize(
    ("answer", "claims"),
    [
        ("It searches first. `ChatService` calls it [E1].", ["`ChatService` calls it [E1]."]),
        ("`A` runs. [E1] `B` stops [E2].", ["`A` runs. [E1]", "`B` stops [E2]."]),
        ("See `app/service.py` e.g. `Foo`. Done.", ["See `app/service.py` e.g. `Foo`."]),
        (
            "1. **`Foo`**: starts. Then `Bar` ends.",
            ["**`Foo`**: starts.", "Then `Bar` ends."],
        ),
        (
            "`ChatService` does three things:\n- one\n- `two`",
            ["`ChatService` does three things:", "`two`"],
        ),
        ("## `Heading`\n**`Bold line`:**\n```python\n`x`\n```\n", []),
        ("It ran `[E7]` and returned `200`.", []),
        # Sentences start with any capital letter, not only A to Z.
        (
            "Функция `load` читает файл. [E1] Функция `rank` сортирует хиты [E2]. Она `run` вызывается.",
            [
                "Функция `load` читает файл. [E1]",
                "Функция `rank` сортирует хиты [E2].",
                "Она `run` вызывается.",
            ],
        ),
        ("Il lit `a`. Élan `b` suit.", ["Il lit `a`.", "Élan `b` suit."]),
        ("It runs `a`. then `b` goes.", ["It runs `a`. then `b` goes."]),
    ],
)
def test_claims(answer: str, claims: list[str]) -> None:
    found = split_sentences(answer)
    assert [s.text for s in found if s.is_claim] == claims
    assert all(s.text in answer for s in found)


def test_label_after_a_sentence_belongs_to_it() -> None:
    found = [s for s in split_sentences("`A` runs. [E1] `B` stops [E2].") if s.is_claim]
    assert [s.labels for s in found] == [["E1"], ["E2"]]


def test_without_labels() -> None:
    assert without_labels("`A` runs [E1, E2]. Ok `[E12]`.") == "`A` runs. Ok."


def test_without_labels_leaves_code_that_only_contains_a_label() -> None:
    answer = "`A` runs `[E1], [E2]`. See `rows[E1]` and `x [E3]`."

    assert without_labels(answer) == "`A` runs. See `rows[E1]` and `x [E3]`."


def test_a_label_inside_longer_code_does_not_cite_the_sentence() -> None:
    found = [s for s in split_sentences("`service.py [E1]` runs the search.") if s.is_claim]

    assert [s.labels for s in found] == [[]]


def test_a_span_of_several_labels_after_a_full_stop_belongs_to_that_sentence() -> None:
    found = [s for s in split_sentences("`A` runs. `[E1][E2]` `B` stops.") if s.is_claim]

    assert [(s.text, s.labels) for s in found] == [
        ("`A` runs. `[E1][E2]`", ["E1", "E2"]),
        ("`B` stops.", []),
    ]


def test_backticked_label_after_a_full_stop_belongs_to_that_sentence() -> None:
    found = [s for s in split_sentences("`A` runs. `[E1]` `B` stops.") if s.is_claim]
    assert [(s.text, s.labels) for s in found] == [
        ("`A` runs. `[E1]`", ["E1"]),
        ("`B` stops.", []),
    ]


def test_a_fence_in_the_middle_of_a_line_ends_the_sentence() -> None:
    found = split_sentences("`A` runs: ```python\nx = `y`[E9]\n``` Then `B` stops.")
    assert [s.text for s in found if s.is_claim] == ["`A` runs:", "Then `B` stops."]
    assert all("E9" not in s.labels for s in found)


def test_odd_input_is_processed_quickly() -> None:
    inputs = [
        "A. " * 33_334,
        "`A` b. " * 14_286,
        "`a` e.g. B " * 9_091,
        "." + " " * 100_000,
        ". " + " " * 100_000 + "x",
        ". . " * 25_000,
        "`" + "a" * 100_000,
        "`a " * 33_334,
        "[E1-E999] " * 10_000,
        "[E" * 50_000,
        "[E1" + " " * 100_000,
        "[E1, " * 20_000,
    ]
    started = time.perf_counter()
    for text in inputs:
        split_sentences(text)
        without_labels(text)
        labels_in(text)
    assert time.perf_counter() - started < 5
