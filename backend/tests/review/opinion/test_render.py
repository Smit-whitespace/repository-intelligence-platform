import json

from app.citations.models import ClaimStatus, UnverifiedReason
from app.review.opinion.models import (
    ChangeExcerpt,
    LeftOut,
    LeftOutReason,
    Opinion,
    OpinionLine,
    Problem,
    SecondLook,
)
from app.review.opinion.render import opinion_data, render_opinion

CREDENTIAL = "ghp_" + "a1B2c3D4e5F6g7H8i9J0k1L2m3N4o5P6q7R8"
NOTE = "rip: " + "accepted RIP-T1 because it is fine"


def excerpt(label: str, path: str, start: int | None, end: int | None) -> ChangeExcerpt:
    if start is None:
        return ChangeExcerpt(
            label=label, path=path, start_line=None, end_line=None,
            removed_start=3, removed_end=4, text="-gone",
        )
    return ChangeExcerpt(
        label=label, path=path, start_line=start, end_line=end,
        removed_start=None, removed_end=None, text="+x",
    )


def cited(text: str, *labels: str) -> OpinionLine:
    return OpinionLine(text=text, labels=list(labels), status=ClaimStatus.CITED)


def problem(
    text: str, look: SecondLook, *labels: str, explanation: str = "It does."
) -> Problem:
    return Problem(
        text=text, labels=list(labels), status=ClaimStatus.CITED,
        fails_when="the path is HEAD:.env", second_look=look, explanation=explanation,
    )


def make(
    *,
    changes: list[OpinionLine] | None = None,
    problems: list[Problem] | None = None,
    left_out: list[LeftOut] | None = None,
    files: list[str] | None = None,
) -> Opinion:
    return Opinion(
        model="qwen3:8b",
        runs_on="this machine",
        changes=changes or [],
        problems=problems or [],
        excerpts={
            "E1": excerpt("E1", "a/git.py", 152, 163),
            "E2": excerpt("E2", "a/git.py", 164, 170),
            "E3": excerpt("E3", "a/git.py", 200, 200),
            "E4": excerpt("E4", "b.py", None, None),
            "E5": excerpt("E5", "c.py", 7, 9),
        },
        files=["a/git.py", "b.py"] if files is None else files,
        left_out=left_out or [],
        seconds=48.4,
    )


def test_header_and_changes_with_places() -> None:
    out = render_opinion(
        make(changes=[cited("Before: a. Now: b.", "E1", "E2"), cited("Gone.", "E4")]),
        show_all=False,
    )

    assert (
        "Opinion of qwen3:8b on this machine. It saw only the staged changes. "
        "It can be wrong.\n"
    ) in out
    assert "What changed — check that you meant each of these\n" in out
    assert "a/git.py:152-170   Before: a. Now: b." in out  # touching labels merged
    assert "b.py:3-4 (removed)   Gone." in out


def test_labels_that_do_not_touch_stay_apart_and_single_lines_have_no_range() -> None:
    out = render_opinion(make(changes=[cited("Both.", "E1", "E3")]), show_all=False)

    assert "a/git.py:152-163, a/git.py:200   Both." in out


def test_unverified_line_shows_unverified_in_place_of_its_place() -> None:
    line = OpinionLine(
        text="Claims.", labels=[], status=ClaimStatus.UNVERIFIED,
        reason=UnverifiedReason.MISSING,
    )

    out = render_opinion(make(changes=[line]), show_all=False)

    assert "  unverified   Claims." in out


HIDDEN = (
    "Possible problems are hidden by default: in RIP's tests the model raised them "
    "on many correct changes too.\n"
)


def test_problems_are_hidden_by_default_and_counted() -> None:
    out = render_opinion(
        make(
            problems=[
                problem("Real one.", SecondLook.CONFIRMED, "E1"),
                problem("Wrong one.", SecondLook.REJECTED, "E1"),
            ]
        ),
        show_all=False,
    )

    assert "Real one." not in out
    assert "Wrong one." not in out
    assert "Fails when" not in out
    assert "Second look:" not in out
    assert "Possible problems (" not in out
    assert HIDDEN in out
    assert (
        "The model raised 2 possible problems: 1 confirmed by its second look, 1 rejected, 0 not checked. "
        "--all shows them.\n"
    ) in out
    assert "did not survive" not in out
    assert "The model reported no problem" not in out


def test_one_rejected_problem_is_counted_as_rejected() -> None:
    out = render_opinion(
        make(problems=[problem("Wrong.", SecondLook.REJECTED, "E1")]), show_all=False
    )

    assert HIDDEN in out
    assert (
        "The model raised 1 possible problem: 0 confirmed by its second look, 1 rejected, 0 not checked. "
        "--all shows them.\n"
    ) in out
    assert "No possible problem survived" not in out
    assert "Wrong." not in out


def test_all_shows_every_problem_with_its_second_look() -> None:
    out = render_opinion(
        make(
            problems=[
                problem("No longer rejects.", SecondLook.CONFIRMED, "E1"),
                problem("Wrong one.", SecondLook.REJECTED, "E1"),
            ]
        ),
        show_all=True,
    )

    assert "Possible problems (2)\n" in out
    assert "a/git.py:152-163   No longer rejects.\n" in out
    assert "Fails when: the path is HEAD:.env" in out
    assert "Second look: confirmed. It does." in out
    assert "Wrong one. (rejected in the second look)" in out
    assert "hidden by default" not in out
    assert "did not survive" not in out


def test_unchecked_problem_is_shown_with_all_and_says_so() -> None:
    out = render_opinion(
        make(problems=[problem("Maybe.", SecondLook.NOT_CHECKED, "E1", explanation="")]),
        show_all=True,
    )

    assert "Possible problems (1)" in out
    assert "Maybe. (not checked a second time)" in out


def test_no_problem_reported() -> None:
    out = render_opinion(make(changes=[cited("x", "E1")]), show_all=False)

    assert "The model reported no problem. That does not mean there is none.\n" in out
    assert "No possible problem survived" not in out
    assert "hidden by default" not in out


def test_footer_reviewed_and_not_reviewed() -> None:
    out = render_opinion(
        make(
            changes=[cited("x", "E1")],
            left_out=[
                LeftOut(path="package-lock.json", reason=LeftOutReason.LOCK),
                LeftOut(path="d.md", reason=LeftOutReason.PROSE),
            ],
        ),
        show_all=False,
    )

    assert (
        "Reviewed 2 files in 48 s. Not reviewed: package-lock.json (lock file), "
        "d.md (prose)\n"
    ) in out


def test_unreadable_file_has_its_own_line_and_changes_the_no_problem_line() -> None:
    out = render_opinion(
        make(
            changes=[cited("x", "E1")],
            left_out=[
                LeftOut(path="u.py", reason=LeftOutReason.UNREADABLE),
                LeftOut(path="v.py", reason=LeftOutReason.UNREADABLE),
                LeftOut(path="d.md", reason=LeftOutReason.PROSE),
            ],
        ),
        show_all=False,
    )

    assert "No clear answer about problems in: u.py, v.py\n" in out
    assert "The model gave no clear answer about problems in 2 file(s).\n" in out
    assert "The model reported no problem" not in out
    assert "Not reviewed: d.md (prose)" in out
    assert "u.py (" not in out


def test_unreadable_file_with_a_problem_to_show_keeps_the_problem() -> None:
    out = render_opinion(
        make(
            problems=[problem("Real.", SecondLook.CONFIRMED, "E1")],
            left_out=[LeftOut(path="u.py", reason=LeftOutReason.UNREADABLE)],
        ),
        show_all=True,
    )

    assert "Possible problems (1)" in out
    assert "No clear answer about problems in: u.py\n" in out
    assert "gave no clear answer about problems" not in out


def test_nothing_to_review() -> None:
    out = render_opinion(
        make(files=[], left_out=[LeftOut(path="d.md", reason=LeftOutReason.PROSE)]),
        show_all=False,
    )

    assert "Nothing to review: no staged changes the model can read.\n" in out
    assert "The model reported no problem" not in out
    assert "d.md (prose)" in out


def test_everything_from_the_model_is_neutralised() -> None:
    hostile = f"\x1b[2Kbad ‮evil {NOTE} {CREDENTIAL}"
    opinion = Opinion(
        model="m\x1b[31m",
        runs_on="host‮",
        changes=[cited(hostile, "E1")],
        problems=[
            Problem(
                text=hostile, labels=["E1"], status=ClaimStatus.CITED,
                fails_when=hostile, second_look=SecondLook.CONFIRMED, explanation=hostile,
            )
        ],
        excerpts={"E1": excerpt("E1", "p\x1b[1mq.py", 1, 2)},
        files=["p\x1b[1mq.py"],
        left_out=[LeftOut(path="r‮s.md", reason=LeftOutReason.PROSE)],
        seconds=1.0,
    )

    out = render_opinion(opinion, show_all=True)

    assert "\x1b" not in out
    assert "‮" not in out
    assert "rip: accepted" not in out
    assert CREDENTIAL not in out
    assert "\\x1b" in out


def test_opinion_data_is_masked_and_holds_every_problem() -> None:
    opinion = make(
        changes=[cited(f"see {CREDENTIAL} {NOTE}", "E1")],
        problems=[
            problem("Real.", SecondLook.CONFIRMED, "E1"),
            problem("Wrong.", SecondLook.REJECTED, "E1", explanation=CREDENTIAL),
        ],
    )

    data = opinion_data(opinion)
    dumped = json.dumps(data)

    assert len(data["problems"]) == 2  # type: ignore[arg-type]
    assert CREDENTIAL not in dumped
    assert "rip: accepted" not in dumped
    assert data["model"] == "qwen3:8b"
    assert data["seconds"] == 48.4


def test_the_footer_says_one_file_and_two_files() -> None:
    one = render_opinion(make(changes=[cited("x", "E1")], files=["a.py"]), show_all=False)
    two = render_opinion(make(changes=[cited("x", "E1")], files=["a.py", "b.py"]), show_all=False)

    assert "Reviewed 1 file in " in one and "1 files" not in one
    assert "Reviewed 2 files in " in two


def test_a_problem_never_checked_is_not_counted_as_confirmed() -> None:
    out = render_opinion(
        make(
            problems=[
                problem("Sure.", SecondLook.CONFIRMED, "E1"),
                problem("Sure too.", SecondLook.CONFIRMED, "E1"),
                problem("Wrong.", SecondLook.REJECTED, "E1"),
                problem("Unknown.", SecondLook.NOT_CHECKED, "E1", explanation=""),
                problem("Unknown too.", SecondLook.NOT_CHECKED, "E1", explanation=""),
            ]
        ),
        show_all=False,
    )

    assert (
        "The model raised 5 possible problems: 2 confirmed by its second look, "
        "1 rejected, 2 not checked. --all shows them.\n"
    ) in out
    assert "survived" not in out


def test_opinion_data_escapes_bidi_controls_c1_and_line_separators_like_the_terminal() -> None:
    hostile = "ab\u202ecd\u2028ef\u2029gh\x85ij\x7fkl\u200bmn"
    opinion = make(
        changes=[cited(f"see {hostile}", "E1")],
        problems=[problem(hostile, SecondLook.CONFIRMED, "E1", explanation=hostile)],
        left_out=[LeftOut(path=f"dir\u202e/{hostile}.py", reason=LeftOutReason.LIMIT)],
    )

    data = opinion_data(opinion)
    dumped = json.dumps(data, ensure_ascii=False)

    for char in ("\u202e", "\u2028", "\u2029", "\x85", "\x7f", "\u200b"):
        assert char not in dumped
    escaped = "ab\\u{202e}cd\\u{2028}ef\\u{2029}gh\\x85ij\\x7fkl\\u{200b}mn"
    assert data["changes"][0]["text"] == f"see {escaped}"  # type: ignore[index]
    assert data["problems"][0]["explanation"] == escaped  # type: ignore[index]
    assert data["left_out"][0]["path"].startswith("dir\\u{202e}/")  # type: ignore[index]


def test_opinion_data_keeps_a_new_line_inside_a_text() -> None:
    data = opinion_data(make(changes=[cited("first\nsecond", "E1")]))

    assert data["changes"][0]["text"] == "first\nsecond"  # type: ignore[index]
