"""Tests for stopping an answer that repeats itself."""

from app.chat.repetition import (
    MAX_SENTENCE_REPEATS,
    MIN_SENTENCE_LENGTH,
    RepetitionGuard,
)

SENTENCE = "The retrieval service ranks chunks by similarity."
OTHER = "The context assembly builds the prompt for the model."
THIRD = "The chat service streams the answer to the browser."


def run(pieces: list[str]) -> tuple[int | None, int]:
    """Feed ``pieces`` and return (piece index, kept chars) of the stop."""

    guard = RepetitionGuard()

    for index, piece in enumerate(pieces):
        kept = guard.add(piece)

        if kept is not None:
            return index, kept

    return -1, 0


def stopped_text(pieces: list[str]) -> str | None:
    """The text that survives, or None if the guard never stopped."""

    index, kept = run(pieces)

    if index < 0:
        return None

    return "".join(pieces[:index]) + pieces[index][:kept]


def test_limits_are_the_agreed_values() -> None:
    assert MAX_SENTENCE_REPEATS == 3
    assert MIN_SENTENCE_LENGTH == 30


def test_the_third_copy_does_not_stop_it() -> None:
    assert stopped_text([(SENTENCE + " ") * 3 + "Then it ends. "]) is None


def test_the_fourth_copy_stops_it_and_keeps_three() -> None:
    text = (SENTENCE + " ") * 5

    kept = stopped_text([text])

    assert kept is not None
    assert kept.count(SENTENCE) == 3


def test_a_short_sentence_repeated_does_not_stop_it() -> None:
    assert stopped_text(["Yes, it is. " * 10]) is None


def test_a_cycle_of_three_sentences_stops() -> None:
    cycle = f"{SENTENCE} {OTHER} {THIRD} "

    kept = stopped_text([cycle * 6])

    assert kept is not None
    assert kept.count(SENTENCE) == 3
    assert kept.count(OTHER) == 3
    assert kept.count(THIRD) == 3


def test_lines_end_a_sentence_without_punctuation() -> None:
    line = "A long line with no full stop at all here"

    assert stopped_text([(line + "\n") * 5]) is not None


def assert_same_stop(whole: str | None, other: str | None) -> None:
    """Both stopped at the same sentence.

    Text streamed before the fourth copy was known to be one stays, so a
    text cut into small pieces keeps at most that copy more than the same
    text in one piece. It never keeps less, and never stops later.
    """

    assert whole is not None
    assert other is not None
    assert other.startswith(whole)
    assert whole.count(SENTENCE) == 3
    assert other.count(SENTENCE) in (3, 4)


def test_the_result_does_not_depend_on_how_the_text_is_cut() -> None:
    text = f"Intro text that is long enough to count. {SENTENCE} " * 6

    whole = stopped_text([text])

    assert_same_stop(whole, stopped_text(list(text)))
    assert_same_stop(
        whole,
        stopped_text([text[:23], text[23:131], text[131:]]),
    )


def test_a_fourth_copy_that_began_in_an_earlier_piece_keeps_nothing_of_it() -> None:
    first = (SENTENCE + " ") * 3 + SENTENCE[:20]

    guard = RepetitionGuard()

    assert guard.add(first) is None
    # A sentence is only known to be over when the next one starts.
    assert guard.add(SENTENCE[20:] + " And then something else.") == 0


def test_a_fourth_copy_inside_a_piece_is_cut_where_it_starts() -> None:
    first = (SENTENCE + " ") * 3
    text = first + SENTENCE + " And then something else."

    guard = RepetitionGuard()

    assert guard.add(text) == len(first)


def test_repeated_lines_in_a_code_block_do_not_count() -> None:
    line = "    result = compute_everything(first, second)"
    block = "```python\n" + (line + "\n") * 8 + "```\n"

    assert stopped_text([block]) is None


def test_sentences_after_a_code_block_still_count() -> None:
    line = "    result = compute_everything(first, second)"
    block = "```python\n" + (line + "\n") * 8 + "```\n"

    kept = stopped_text([block + (SENTENCE + " ") * 5])

    assert kept is not None
    assert kept.count(SENTENCE) == 3


def test_a_code_block_cut_into_characters_is_still_ignored() -> None:
    line = "    result = compute_everything(first, second)"
    block = "```\n" + (line + "\n") * 8 + "```\n"

    assert stopped_text(list(block)) is None


def test_a_citation_label_ends_the_sentence_with_it() -> None:
    text = f"{SENTENCE} [E3] " * 5

    kept = stopped_text([text])

    assert kept is not None
    assert kept.count(f"{SENTENCE} [E3]") == 3


def test_sentences_with_different_labels_are_different() -> None:
    text = "".join(f"{SENTENCE} [E{n}] " for n in range(1, 8))

    assert stopped_text([text]) is None


def test_a_label_split_across_pieces_ends_the_sentence() -> None:
    text = f"{SENTENCE} [E3] " * 5

    assert_same_stop(stopped_text([text]), stopped_text(list(text)))


def test_a_bracket_that_is_not_a_label_starts_the_next_sentence() -> None:
    text = f"{SENTENCE} [see below] " * 5

    kept = stopped_text([text])

    assert kept is not None
    assert kept.count(f"[see below] {SENTENCE}") == 3


def test_whitespace_runs_count_as_one_space() -> None:
    text = "".join(
        SENTENCE.replace(" ", spacing) + "\n"
        for spacing in (" ", "  ", "\t", " ", "   ")
    )

    assert stopped_text([text]) is not None


def test_a_dot_inside_a_number_does_not_end_a_sentence() -> None:
    text = "Version 3.14 of the retrieval service is current.\n"

    guard = RepetitionGuard()

    assert guard.add(text * 3) is None


FUNCTIONS = ("load_chunks", "rank_hits", "build_prompt", "stream_answer", "check_labels")


def test_a_list_whose_items_share_a_file_line_finishes() -> None:
    text = "".join(
        f"- **Function:** `{name}` does its own part of the work here.\n"
        "- **File:** `backend/app/chat/service.py`\n"
        for name in FUNCTIONS
    )

    assert stopped_text([text]) is None
    assert stopped_text(list(text)) is None


def test_a_list_whose_items_end_with_the_same_sentence_finishes() -> None:
    text = "".join(
        f"- `{name}` does its own part of the work here. "
        "It raises `WorkspaceError` when the path is not allowed.\n"
        for name in FUNCTIONS
    )

    assert stopped_text([text]) is None
    assert stopped_text(list(text)) is None


def test_a_list_whose_items_differ_only_in_their_code_finishes() -> None:
    text = "".join(
        "Here is how this step is used by the caller.\n"
        f"```python\n{name}(first, second)\n```\n"
        for name in FUNCTIONS
    )

    assert stopped_text([text]) is None
    assert stopped_text(list(text)) is None


def test_a_loop_that_contains_a_code_block_stops() -> None:
    text = (SENTENCE + "\n```python\nrun_the_step(first)\n```\n") * 8

    whole = stopped_text([text])

    assert whole is not None
    assert whole.count(SENTENCE) == 3
    assert_same_stop(whole, stopped_text(list(text)))


def test_a_loop_cut_in_the_middle_of_a_sentence_still_stops() -> None:
    text = (SENTENCE + " ") * 6

    assert_same_stop(
        stopped_text([text]),
        stopped_text([text[:7], text[7:60], text[60:]]),
    )


def test_a_loop_with_a_repeated_short_sentence_stops() -> None:
    text = "The service validates the path before reading. Done. " * 8

    whole = stopped_text([text])

    assert whole is not None
    assert whole.count("The service validates the path before reading.") == 3
    assert stopped_text(list(text)) is not None
    assert stopped_text([text[:20], text[20:77], text[77:]]) is not None


def test_a_new_short_sentence_clears_the_counts_once() -> None:
    text = "".join(f"{SENTENCE} Step {n}. " for n in range(6))

    assert stopped_text([text]) is None
