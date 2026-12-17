"""Tests for cutting code into labelled excerpts."""

import time

import pytest

from app.citations.excerpts import MAX_EXCERPT_LINES, split_excerpts

_FUNCTION = "def work():\n" + "\n".join(f"    step_{i}()" for i in range(59))
_NO_BLANKS = "\n".join(f"line {i}" for i in range(100))
_CASES = [
    _FUNCTION,
    _NO_BLANKS,
    "\n\n  first()\n" + "\n".join(f"x{i}" for i in range(20)) + "\n\n\n",
    "only one line",
    "a\r\nb\r\n\f\r\nc\r\nd\r\ne\r\nf\r\ng\r\nh\r\ni\r\nj\r\nk\r\nl\r\nm\r\nn",
]


@pytest.mark.parametrize("content", _CASES)
def test_pieces_rebuild_the_content(content: str) -> None:
    pieces = split_excerpts(content, 1)

    assert "\n".join(p.shown for p in pieces) == content
    assert all(p.end_line - p.start_line + 1 <= MAX_EXCERPT_LINES for p in pieces)


@pytest.mark.parametrize("content", _CASES)
def test_ranges_match_the_file(content: str) -> None:
    first = 40
    lines = content.split("\n")

    for p in split_excerpts(content, first):
        assert lines[p.start_line - first : p.end_line - first + 1] == p.text.split("\n")


def test_cuts_at_a_blank_line() -> None:
    content = "\n".join([*(f"a{i}" for i in range(8)), "", *(f"b{i}" for i in range(8))])

    pieces = split_excerpts(content, 10)

    assert [(p.start_line, p.end_line) for p in pieces] == [(10, 17), (19, 26)]


def test_never_separates_a_decorator_from_its_function() -> None:
    body = [f"    a{i}()" for i in range(11)]
    content = "\n".join(["def one():", *body, "@decorator", "def two():", "    pass", "    more", "    more"])

    pieces = split_excerpts(content, 1)

    for piece in pieces:
        assert not piece.text.endswith("@decorator")
    assert any(p.text.startswith("@decorator\ndef two") for p in pieces)


def test_cuts_before_a_definition() -> None:
    content = "\n".join([*(f"x{i} = {i}" for i in range(9)), "def f():", "    pass", "    pass", "    pass", "    pass"])

    pieces = split_excerpts(content, 1)

    assert [(p.start_line, p.end_line) for p in pieces] == [(1, 9), (10, 14)]


def test_no_blank_line_cuts_at_12() -> None:
    content = "\n".join(f"line {i}" for i in range(30))

    pieces = split_excerpts(content, 1)

    assert [p.end_line - p.start_line + 1 for p in pieces] == [12, 12, 6]


@pytest.mark.parametrize("content", ["", "\n\n\n", "  \n\t\n\f"])
def test_blank_content_has_no_pieces(content: str) -> None:
    assert split_excerpts(content, 1) == []


def test_odd_input_stays_fast() -> None:
    started = time.perf_counter()

    split_excerpts("x" * 2_000_000, 1)
    split_excerpts(" " * 2_000_000 + "\n" + "y", 1)
    split_excerpts("\n" * 200_000 + "z", 1)
    split_excerpts("\n".join(" " * 1000 for _ in range(5000)), 1)

    assert time.perf_counter() - started < 5


def _ranges(content: str) -> list[tuple[int, int]]:
    return [(p.start_line, p.end_line) for p in split_excerpts(content, 1)]


def _plain(count: int, prefix: str = "p") -> list[str]:
    return [f"{prefix}{i} = {i}" for i in range(count)]


@pytest.mark.parametrize(("count", "expected"), [(12, [(1, 12)]), (13, [(1, 12), (13, 13)])])
def test_a_tail_longer_than_12_lines_is_cut(count: int, expected: list[tuple[int, int]]) -> None:
    assert _ranges("\n".join(_plain(count))) == expected


@pytest.mark.parametrize(("good_place", "first_end"), [(3, 12), (4, 4), (5, 5)])
def test_a_piece_has_at_least_4_lines(good_place: int, first_end: int) -> None:
    content = "\n".join([*_plain(good_place), "", *_plain(20, "q")])

    assert _ranges(content)[0] == (1, first_end)


@pytest.mark.parametrize("indent", ["", "    "])
def test_never_cuts_right_after_a_decorator(indent: str) -> None:
    content = "\n".join([*_plain(8), f"{indent}@decorator", f"{indent}def f():", *_plain(10, "q")])

    assert _ranges(content)[0] == (1, 8)


def test_cuts_at_the_last_good_place_in_the_window() -> None:
    content = "\n".join([*_plain(5), "", *_plain(3, "q"), "", *_plain(20, "r")])

    assert _ranges(content)[0] == (1, 9)


@pytest.mark.parametrize(
    "line",
    [
        "def f():",
        "async def f():",
        "class A:",
        "export const x = 1",
        "function f() {",
        "const x = 1",
        "# Heading",
        "###### Deep heading",
        "@decorator",
        "    def method(self):",
        "\tclass Inner:",
    ],
)
def test_each_definition_keyword_starts_a_piece(line: str) -> None:
    content = "\n".join([*_plain(8), line, *_plain(10, "q")])

    assert _ranges(content)[0] == (1, 8)


@pytest.mark.parametrize("line", ["define = 1", "classes = []", "#hashtag", "constant = 1"])
def test_other_lines_are_not_definitions(line: str) -> None:
    content = "\n".join([*_plain(8), line, *_plain(10, "q")])

    assert _ranges(content)[0] == (1, 12)


def test_text_is_trimmed_and_blank_lines_stay_with_the_piece_before() -> None:
    content = "\n\n" + "\n".join(_plain(8)) + "\n\n\n" + "\n".join(_plain(8, "q")) + "\n\n"

    first, second = split_excerpts(content, 1)

    assert first.shown.startswith("\n\np0")
    assert first.shown.endswith("p7 = 7\n\n")
    assert second.shown.startswith("q0")
    assert second.shown.endswith("q7 = 7\n\n")
    for piece in (first, second):
        assert piece.text.split("\n")[0].strip()
        assert piece.text.split("\n")[-1].strip()
    assert (first.start_line, first.end_line) == (3, 10)
    assert (second.start_line, second.end_line) == (13, 20)
