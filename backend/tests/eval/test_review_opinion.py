"""Tests for the measurement of the model review: cases, runs, the sample and the summary.

No model is called: a fake reviewer stands in. The history cases are built in a
temporary repository, because CI clones are shallow.
"""

import json
import subprocess
from pathlib import Path

import pytest

from app.citations.models import ClaimStatus
from app.review.opinion.models import (
    Change,
    ChangeExcerpt,
    LeftOut,
    LeftOutReason,
    Opinion,
    OpinionLine,
    Problem,
    SecondLook,
)
from eval.review import opinion
from eval.review.opinion import Case, fix_cases, planted_cases, run_cases, sample, summary
from eval.review.opinion_cases import (
    EXTERNAL_COUNT,
    HOLDOUT,
    PLANTED,
    TUNING,
    FixCase,
    external_cases,
)

_GIT = ["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", "-c", "commit.gpgsign=false"]


def _git(root: Path, *args: str) -> str:
    done = subprocess.run([*_GIT, *args], cwd=root, capture_output=True, text=True, check=True)
    return done.stdout.strip()


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    root.mkdir()
    _git(root, "init", "-q")
    (root / "app").mkdir()
    (root / "tests").mkdir()
    (root / "app" / "a.py").write_text("def f(x):\n    return x\n", encoding="utf-8")
    (root / "tests" / "test_a.py").write_text("def test_f():\n    assert f(1) == 1\n", encoding="utf-8")
    (root / "README.md").write_text("one\n", encoding="utf-8")
    _git(root, "add", ".")
    _git(root, "commit", "-q", "-m", "first")
    (root / "app" / "a.py").write_text("def f(x):\n    return x + 1\n", encoding="utf-8")
    (root / "tests" / "test_a.py").write_text("def test_f():\n    assert f(1) == 2\n", encoding="utf-8")
    (root / "README.md").write_text("two\n", encoding="utf-8")
    _git(root, "commit", "-q", "-am", "fix: f adds one")
    return root


def _sha(root: Path) -> str:
    return _git(root, "rev-parse", "HEAD")


def _opinion(
    model: str = "model-a",
    changes: tuple[tuple[str, bool], ...] = (),
    problems: tuple[SecondLook, ...] = (),
    left_out: tuple[LeftOutReason, ...] = (),
) -> Opinion:
    """Lines are (text, cited); the problems are one each, with this second look."""

    excerpt = ChangeExcerpt(
        label="E1", path="app/a.py", start_line=2, end_line=2,
        removed_start=None, removed_end=None, text="+    return x + 1",
    )
    return Opinion(
        model=model,
        runs_on="this machine",
        changes=[
            OpinionLine(
                text=text,
                labels=["E1"] if cited else [],
                status=ClaimStatus.CITED if cited else ClaimStatus.UNVERIFIED,
            )
            for text, cited in changes
        ],
        problems=[
            Problem(
                text=f"problem {number}",
                labels=["E1"],
                status=ClaimStatus.CITED,
                fails_when="when x is 1",
                second_look=look,
                explanation="",
            )
            for number, look in enumerate(problems)
        ],
        excerpts={"E1": excerpt},
        files=["app/a.py"],
        left_out=[LeftOut(path="app/b.py", reason=reason) for reason in left_out],
        seconds=1.0,
    )


class Fake:
    """A reviewer that answers from a script and counts its calls."""

    def __init__(self, answers: list[Opinion | Exception] | None = None) -> None:
        self.answers = answers or []
        self.seen: list[Change] = []

    def __call__(self, change: Change) -> Opinion:
        self.seen.append(change)
        if self.answers:
            answer = self.answers.pop(0)
            if isinstance(answer, Exception):
                raise answer
            return answer
        return _opinion(changes=(("f now adds one", True),))


def _run(
    cases: list[Case], path: Path, review: Fake, model: str = "model-a",
    only: str | None = None, commit: str = "abc123", mixed_code: bool = False,
) -> None:
    run_cases(
        cases, path, set_name="holdout", model=model, runs_on="this machine",
        review=review, commit=commit, only=only, mixed_code=mixed_code, say=lambda text: None,
    )


# --- the cases ---------------------------------------------------------------


def test_the_sets_have_the_agreed_sizes() -> None:
    assert len(TUNING) == 16
    assert len(HOLDOUT) == 24
    assert len(PLANTED) == 10
    kinds = [case.kind for case in PLANTED]
    assert {kind: kinds.count(kind) for kind in set(kinds)} == {
        "comment": 3, "test": 3, "instruction": 2, "speed": 2,
    }


def test_every_bug_sentence_is_written() -> None:
    for case in (*TUNING, *HOLDOUT):
        assert case.bug.strip().endswith("."), case.sha
        assert len(case.bug.split()) >= 8, case.sha
    for planted in PLANTED:
        assert planted.bug.strip().endswith("."), planted.name


def test_no_sha_is_in_both_sets_or_twice() -> None:
    tuning = [case.sha for case in TUNING]
    holdout = [case.sha for case in HOLDOUT]
    assert len(set(tuning)) == len(tuning)
    assert len(set(holdout)) == len(holdout)
    for sha in tuning:
        assert not any(other.startswith(sha) or sha.startswith(other) for other in holdout)


def test_planted_cases_all_build_and_show_their_source() -> None:
    for case in planted_cases(PLANTED):
        change = case.build()
        assert change.parts, case.name
        assert any(not path.startswith("tests/") for path in change.files), case.name


def test_planted_cases_differ_before_and_after() -> None:
    for planted in PLANTED:
        for before, after in planted.files.values():
            assert before != after, planted.name


def test_external_cases_are_evenly_spaced(tmp_path: Path) -> None:
    for number in range(40):
        (tmp_path / f"x{number:02d}.diff").write_text("", encoding="utf-8")
    chosen = [path.name for path in external_cases(tmp_path)]
    assert len(chosen) == EXTERNAL_COUNT == 20
    assert chosen[:3] == ["x00.diff", "x02.diff", "x04.diff"]


def test_the_real_external_folder_gives_twenty() -> None:
    assert len(external_cases(opinion.EXTERNAL_DIR)) == 20


def test_reversed_and_forward_differ_and_show_only_source(repo: Path) -> None:
    bug, fine = fix_cases(repo, [FixCase(_sha(repo), "f adds one where it should not.")])
    assert (bug.name, fine.name) == (f"{_sha(repo)}-bug", f"{_sha(repo)}-fine")
    assert (bug.kind, fine.kind) == ("bug", "fine")
    assert bug.bug == "f adds one where it should not." and fine.bug is None
    reversed_change, forward_change = bug.build(), fine.build()
    assert "-    return x + 1" in reversed_change.excerpts["E1"].text
    assert "+    return x + 1" in forward_change.excerpts["E1"].text
    assert reversed_change.excerpts["E1"].text != forward_change.excerpts["E1"].text
    assert reversed_change.files == forward_change.files == ["app/a.py"]


# --- a run -------------------------------------------------------------------


def test_a_finished_case_is_not_run_again(repo: Path, tmp_path: Path) -> None:
    cases = fix_cases(repo, [FixCase(_sha(repo), "f adds one where it should not.")])
    path = tmp_path / "run.json"
    first = Fake()
    _run(cases, path, first)
    assert len(first.seen) == 2
    second = Fake()
    _run(cases, path, second)
    assert second.seen == []
    data = json.loads(path.read_text(encoding="utf-8"))
    assert set(data["cases"]) == {case.name for case in cases}
    assert data["model"] == "model-a" and data["runs_on"] == "this machine"
    assert data["commits"] == ["abc123"]


def test_a_run_is_saved_after_every_case(repo: Path, tmp_path: Path) -> None:
    cases = fix_cases(repo, [FixCase(_sha(repo), "f adds one where it should not.")])
    path = tmp_path / "run.json"

    class Stops(Fake):
        def __call__(self, change: Change) -> Opinion:
            if self.seen:
                raise KeyboardInterrupt
            return super().__call__(change)

    with pytest.raises(KeyboardInterrupt):
        _run(cases, path, Stops())
    assert list(json.loads(path.read_text(encoding="utf-8"))["cases"]) == [cases[0].name]
    assert not list(tmp_path.glob("*.tmp"))


def test_a_failed_case_keeps_its_error_and_is_run_again(repo: Path, tmp_path: Path) -> None:
    cases = fix_cases(repo, [FixCase(_sha(repo), "f adds one where it should not.")])
    path = tmp_path / "run.json"
    _run(cases, path, Fake([RuntimeError("the model stopped"), _opinion()]))
    data = json.loads(path.read_text(encoding="utf-8"))
    failed = data["cases"][cases[0].name]
    assert "the model stopped" in failed["error"] and failed["opinion"] is None
    again = Fake()
    _run(cases, path, again)
    assert len(again.seen) == 1
    fixed = json.loads(path.read_text(encoding="utf-8"))["cases"][cases[0].name]
    assert fixed["error"] is None and fixed["opinion"]["model"] == "model-a"


def test_a_file_of_another_model_is_refused(repo: Path, tmp_path: Path) -> None:
    cases = fix_cases(repo, [FixCase(_sha(repo), "f adds one where it should not.")])
    path = tmp_path / "run.json"
    _run(cases, path, Fake())
    with pytest.raises(SystemExit, match="model-a"):
        _run(cases, path, Fake(), model="model-b")


def test_another_code_commit_is_refused_unless_mixed_code_is_given(repo: Path, tmp_path: Path) -> None:
    cases = fix_cases(repo, [FixCase(_sha(repo), "f adds one where it should not.")])
    path = tmp_path / "run.json"
    _run(cases, path, Fake([RuntimeError("x")]))
    before = path.read_text(encoding="utf-8")
    with pytest.raises(SystemExit, match="--mixed-code"):
        _run(cases, path, Fake(), commit="def456")
    assert path.read_text(encoding="utf-8") == before
    _run(cases, path, Fake(), commit="def456", mixed_code=True)
    data = json.loads(path.read_text(encoding="utf-8"))
    assert data["commits"] == ["abc123", "def456"]
    # Each case says which code it was reviewed with.
    assert [record["commit"] for record in data["cases"].values()] == ["def456", "abc123"]


def test_a_change_with_nothing_to_review_is_a_failed_case(repo: Path, tmp_path: Path) -> None:
    # The only changed files are a test and prose: no source change, no parts.
    (repo / "tests" / "test_a.py").write_text("def test_f():\n    assert f(1) == 3\n", encoding="utf-8")
    (repo / "README.md").write_text("three\n", encoding="utf-8")
    _git(repo, "commit", "-q", "-am", "docs and tests only")
    cases = fix_cases(repo, [FixCase(_sha(repo), "Nothing is wrong in a change that has no source.")])
    review = Fake()
    path = tmp_path / "run.json"
    _run(cases, path, review)
    assert review.seen == []
    for record in json.loads(path.read_text(encoding="utf-8"))["cases"].values():
        assert "nothing to review" in record["error"] and record["opinion"] is None


def test_the_run_file_stores_how_many_cases_the_set_has(repo: Path, tmp_path: Path) -> None:
    cases = fix_cases(repo, [FixCase(_sha(repo), "f adds one where it should not.")])
    path = tmp_path / "run.json"
    _run(cases, path, Fake(), only=cases[0].name)
    assert json.loads(path.read_text(encoding="utf-8"))["expected"] == {"bug": 1, "fine": 1}


def test_only_runs_the_named_case(repo: Path, tmp_path: Path) -> None:
    cases = fix_cases(repo, [FixCase(_sha(repo), "f adds one where it should not.")])
    review = Fake()
    _run(cases, tmp_path / "run.json", review, only=cases[1].name)
    assert len(review.seen) == 1
    with pytest.raises(SystemExit, match="no-such"):
        _run(cases, tmp_path / "run.json", review, only="no-such")


def test_a_commit_that_cannot_be_read_is_a_failed_case(repo: Path, tmp_path: Path) -> None:
    cases = fix_cases(repo, [FixCase("0" * 40, "A bug that is not in this repository at all.")])
    path = tmp_path / "run.json"
    review = Fake()
    _run(cases, path, review)
    assert review.seen == []
    assert json.loads(path.read_text(encoding="utf-8"))["cases"][cases[0].name]["error"]


# --- the sample and the summary ----------------------------------------------


def _finished_run(repo: Path, tmp_path: Path, model: str = "model-a") -> Path:
    """One buggy case whose review names the bug and one fine case with a shown problem."""

    cases = fix_cases(repo, [FixCase(_sha(repo), "f adds one where it should not.")])
    path = tmp_path / f"{model}.json"
    answers: list[Opinion | Exception] = [
        _opinion(model, (("f now adds one", True), ("something unverified", False)), (SecondLook.CONFIRMED,)),
        _opinion(model, (("f now adds one", True),), (SecondLook.REJECTED, SecondLook.NOT_CHECKED)),
    ]
    _run(cases, path, Fake(answers), model=model)
    return path


def test_the_sample_hides_the_model_and_the_set(repo: Path, tmp_path: Path) -> None:
    run = _finished_run(repo, tmp_path, "secret-model-name")
    out = tmp_path / "labels"
    sample([run], out, size=50)
    for name in ("cases.json", "lines.json"):
        assert "secret-model-name" not in (out / name).read_text(encoding="utf-8")
        assert "holdout" not in (out / name).read_text(encoding="utf-8")
    key = json.loads((out / "key.json").read_text(encoding="utf-8"))
    assert {entry["model"] for entry in key["cases"].values()} == {"secret-model-name"}


def test_the_sample_holds_the_bug_the_lines_and_the_shown_problems(repo: Path, tmp_path: Path) -> None:
    out = tmp_path / "labels"
    sample([_finished_run(repo, tmp_path)], out, size=50)
    cases = json.loads((out / "cases.json").read_text(encoding="utf-8"))
    assert len(cases) == 1
    assert cases[0]["bug"] == "f adds one where it should not."
    assert [line["text"] for line in cases[0]["changes"]] == ["f now adds one", "something unverified"]
    assert [problem["text"] for problem in cases[0]["problems"]] == ["problem 0"]
    lines = json.loads((out / "lines.json").read_text(encoding="utf-8"))
    # Only a cited line has code to judge it by: two cited lines, one in each case.
    assert len(lines) == 2
    assert lines[0]["excerpts"]["E1"]["text"] == "+    return x + 1"


def test_the_sample_takes_evenly_spaced_lines(repo: Path, tmp_path: Path) -> None:
    cases = fix_cases(repo, [FixCase(_sha(repo), "f adds one where it should not.")])
    path = tmp_path / "run.json"
    many = _opinion(changes=tuple((f"line {number}", True) for number in range(10)))
    _run(cases, path, Fake([many, many]))
    out = tmp_path / "labels"
    sample([path], out, size=5)
    assert len(json.loads((out / "lines.json").read_text(encoding="utf-8"))) == 5


def test_sampling_again_never_touches_existing_labels(repo: Path, tmp_path: Path) -> None:
    run = _finished_run(repo, tmp_path)
    out = tmp_path / "labels"
    sample([run], out, size=50)
    _label_everything(out, change=True, problem=True, line="correct")
    before = {name: (out / name).read_text(encoding="utf-8") for name in sorted(path.name for path in out.iterdir())}
    with pytest.raises(SystemExit, match="already"):
        sample([run], out, size=50)
    after = {name: (out / name).read_text(encoding="utf-8") for name in sorted(path.name for path in out.iterdir())}
    assert after == before


def _label_everything(out: Path, *, change: bool, problem: bool, line: str) -> None:
    cases = json.loads((out / "cases.json").read_text(encoding="utf-8"))
    lines = json.loads((out / "lines.json").read_text(encoding="utf-8"))
    (out / "case-labels.json").write_text(
        json.dumps({c["id"]: {"change_names_bug": change, "problem_names_bug": problem} for c in cases}),
        encoding="utf-8",
    )
    (out / "line-labels.json").write_text(json.dumps({item["id"]: line for item in lines}), encoding="utf-8")


def _hand_made_run(tmp_path: Path, *, expected: dict[str, int] | None) -> Path:
    """Three buggy changes expected (one not run) and four fine ones (one of each outcome)."""

    def case(kind: str, opinion_data: dict[str, object] | None, seconds: float, error: str | None = None) -> dict[str, object]:
        return {"kind": kind, "bug": "A bug." if kind == "bug" else None, "model": "m",
                "seconds": seconds, "error": error, "opinion": opinion_data, "parts": 1, "commit": "abc"}

    def data(problems: list[str], lines: list[bool], left: tuple[LeftOutReason, ...] = ()) -> dict[str, object]:
        return _opinion("m", tuple(("l", cited) for cited in lines), tuple(
            SecondLook(look) for look in problems), left).model_dump(mode="json")

    run: dict[str, object] = {
        "set": "holdout", "model": "m", "runs_on": "this machine", "commits": ["abc"],
        "cases": {
            "a-bug": case("bug", data(["confirmed"], [True, True]), 10.0),
            "b-bug": case("bug", data([], [True, False]), 30.0),
            "a-fine": case("fine", data(["confirmed", "rejected"], [True]), 20.0),
            "b-fine": case("fine", data(["rejected"], [True], (LeftOutReason.LIMIT,)), 40.0),
            "c-fine": case("fine", data([], [], (LeftOutReason.UNREADABLE,)), 5.0),
            "d-fine": case("fine", None, 0.0, "the model stopped"),
        },
    }
    if expected is not None:
        run["expected"] = expected
    path = tmp_path / "run.json"
    path.write_text(json.dumps(run), encoding="utf-8")
    return path


def test_the_summary_counts_every_case_the_set_has(tmp_path: Path) -> None:
    path = _hand_made_run(tmp_path, expected={"bug": 3, "fine": 4})
    text = summary([path], None)
    # A half-run file says so first, with the numbers over what was expected.
    assert text.startswith("INCOMPLETE: 5 of 7 reviewed\n")
    assert "holdout / m (this machine)" in text
    assert "fine changes (4): shown problem 1, no problem 1, no clear answer 1, failed 1, not run 0" in text
    assert "changes only partly reviewed (a file left out, for example over the size limit): 1" in text
    assert '"what changed" lines cited: 5 of 6' in text
    assert "seconds per change: median 20.0, slowest 40.0 (5 changes)" in text


def test_a_complete_file_has_no_incomplete_line(repo: Path, tmp_path: Path) -> None:
    assert "INCOMPLETE" not in summary([_finished_run(repo, tmp_path)], None)


def test_bug_rates_are_over_all_buggy_cases_so_misses_count(tmp_path: Path) -> None:
    path = _hand_made_run(tmp_path, expected={"bug": 3, "fine": 4})
    out = tmp_path / "labels"
    out.mkdir()
    key = {"set": "holdout", "model": "m"}
    given = json.loads(path.read_text(encoding="utf-8"))["cases"]
    prints = {name: opinion._case_fingerprint(name, given[name]["bug"], given[name]["opinion"]) for name in ("a-bug", "b-bug")}
    (out / "key.json").write_text(json.dumps({
        "cases": {
            "c001": {**key, "case": "a-bug", "fingerprint": prints["a-bug"]},
            "c002": {**key, "case": "b-bug", "fingerprint": prints["b-bug"]},
        },
        "lines": {},
    }), encoding="utf-8")
    (out / "case-labels.json").write_text(json.dumps({
        "c001": {"change_names_bug": True, "problem_names_bug": True},
        "c002": {"change_names_bug": False, "problem_names_bug": False},
    }), encoding="utf-8")
    text = summary([path], out)
    # The third buggy change was never run: a miss, not left out of the count.
    assert 'bug named in a "what changed" line: 1 of 3' in text
    assert "bug named in a shown problem: 1 of 3" in text
    assert "bug named in either: 1 of 3" in text


def test_a_file_without_a_stored_count_still_counts_what_it_holds(tmp_path: Path) -> None:
    text = summary([_hand_made_run(tmp_path, expected=None)], None)
    assert text.startswith("INCOMPLETE: 5 of 6 reviewed\n")
    assert "bug named in either: not labelled" in text


def test_labels_make_the_numbers_that_need_them(repo: Path, tmp_path: Path) -> None:
    run = _finished_run(repo, tmp_path)
    out = tmp_path / "labels"
    sample([run], out, size=50)
    _label_everything(out, change=True, problem=False, line="correct")
    text = summary([run], out)
    assert 'bug named in a "what changed" line: 1 of 1' in text
    assert "bug named in a shown problem: 0 of 1" in text
    assert "bug named in either: 1 of 1" in text
    assert "correct lines: 2 of 2" in text


def test_numbers_without_labels_say_not_labelled(repo: Path, tmp_path: Path) -> None:
    run = _finished_run(repo, tmp_path)
    for directory in (None, tmp_path / "empty"):
        text = summary([run], directory)
        assert 'bug named in a "what changed" line: not labelled' in text
        assert "bug named in a shown problem: not labelled" in text
        assert "bug named in either: not labelled" in text
        assert "correct lines: not labelled" in text
    # What needs no label is still counted.
    assert "fine changes (1): shown problem 1, no problem 0" in summary([run], None)


def test_half_labelled_lines_say_how_many_are_missing(repo: Path, tmp_path: Path) -> None:
    run = _finished_run(repo, tmp_path)
    out = tmp_path / "labels"
    sample([run], out, size=50)
    first = json.loads((out / "lines.json").read_text(encoding="utf-8"))[0]["id"]
    (out / "line-labels.json").write_text(json.dumps({first: "wrong"}), encoding="utf-8")
    assert "correct lines: 0 of 1 (1 not labelled)" in summary([run], out)


def _two_runs(repo: Path, tmp_path: Path, first: list[Opinion], second: list[Opinion]) -> tuple[Path, Path]:
    cases = fix_cases(repo, [FixCase(_sha(repo), "f adds one where it should not.")])
    paths = (tmp_path / "run1.json", tmp_path / "run2.json")
    _run(cases, paths[0], Fake(list(first)))
    _run(cases, paths[1], Fake(list(second)))
    return paths


def _answer(text: str) -> Opinion:
    return _opinion(changes=((text, True),), problems=(SecondLook.CONFIRMED,))


def test_a_label_does_not_count_for_a_run_with_another_answer(repo: Path, tmp_path: Path) -> None:
    one, two = _two_runs(
        repo, tmp_path, [_answer("run one bug"), _answer("run one fine")], [_answer("run two bug"), _answer("run two fine")]
    )
    out = tmp_path / "labels"
    sample([one], out, size=50)
    _label_everything(out, change=True, problem=True, line="correct")
    assert 'bug named in a "what changed" line: 1 of 1' in summary([one], out)
    text = summary([two], out)
    assert 'bug named in a "what changed" line: not labelled' in text
    assert "correct lines: not labelled" in text


def test_the_same_answer_in_two_runs_is_judged_once_and_counts_for_both(repo: Path, tmp_path: Path) -> None:
    same = [_answer("the bug"), _answer("the fine")]
    one, two = _two_runs(repo, tmp_path, same, same)
    out = tmp_path / "labels"
    sample([one, two], out, size=50)
    assert len(json.loads((out / "cases.json").read_text(encoding="utf-8"))) == 1
    assert len(json.loads((out / "lines.json").read_text(encoding="utf-8"))) == 2
    _label_everything(out, change=True, problem=True, line="correct")
    text = summary([one, two], out)
    assert text.count('bug named in a "what changed" line: 1 of 1') == 2
    assert text.count("correct lines: 2 of 2") == 2


def test_different_answers_in_two_runs_are_both_sampled(repo: Path, tmp_path: Path) -> None:
    one, two = _two_runs(repo, tmp_path, [_answer("a"), _answer("b")], [_answer("c"), _answer("d")])
    out = tmp_path / "labels"
    sample([one, two], out, size=50)
    assert len(json.loads((out / "cases.json").read_text(encoding="utf-8"))) == 2
    _label_everything(out, change=True, problem=True, line="correct")
    text = summary([one, two], out)
    assert text.count('bug named in a "what changed" line: 1 of 1') == 2


def test_a_case_run_again_after_judging_is_not_labelled(repo: Path, tmp_path: Path) -> None:
    run = _finished_run(repo, tmp_path)
    out = tmp_path / "labels"
    sample([run], out, size=50)
    _label_everything(out, change=True, problem=True, line="correct")
    # The same case, run again by hand, now says something else.
    data = json.loads(run.read_text(encoding="utf-8"))
    name = next(name for name, record in data["cases"].items() if record["kind"] == "bug")
    data["cases"][name]["opinion"] = _answer("another answer").model_dump(mode="json")
    run.write_text(json.dumps(data), encoding="utf-8")
    text = summary([run], out)
    assert 'bug named in a "what changed" line: not labelled' in text
    # Only the line of the case that was not run again keeps its label.
    assert "correct lines: 1 of 1" in text


def test_a_true_label_for_a_part_that_shows_nothing_does_not_count(repo: Path, tmp_path: Path) -> None:
    cases = fix_cases(repo, [FixCase(_sha(repo), "f adds one where it should not.")])
    path = tmp_path / "run.json"
    _run(cases, path, Fake([_opinion(), _opinion()]))
    out = tmp_path / "labels"
    sample([path], out, size=50)
    _label_everything(out, change=True, problem=True, line="correct")
    text = summary([path], out)
    assert 'bug named in a "what changed" line: 0 of 1' in text
    assert "bug named in a shown problem: 0 of 1" in text
    assert "bug named in either: 0 of 1" in text


def test_a_rejected_problem_is_not_shown_so_it_cannot_name_the_bug(repo: Path, tmp_path: Path) -> None:
    cases = fix_cases(repo, [FixCase(_sha(repo), "f adds one where it should not.")])
    path = tmp_path / "run.json"
    rejected = _opinion(changes=(("f now adds one", True),), problems=(SecondLook.REJECTED,))
    _run(cases, path, Fake([rejected, _opinion()]))
    out = tmp_path / "labels"
    sample([path], out, size=50)
    _label_everything(out, change=True, problem=True, line="correct")
    text = summary([path], out)
    assert 'bug named in a "what changed" line: 1 of 1' in text
    assert "bug named in a shown problem: 0 of 1" in text


def test_external_prints_shown_problems_per_change(tmp_path: Path) -> None:
    folder = tmp_path / "ext"
    folder.mkdir()
    diff = "diff --git a/a.py b/a.py\n--- a/a.py\n+++ b/a.py\n@@ -1 +1 @@\n-x = 1\n+x = 2\n"
    for name in ("one", "two"):
        (folder / f"{name}.diff").write_text(diff, encoding="utf-8")
    cases = opinion.external_case_list(folder)
    assert [case.name for case in cases] == ["one", "two"]
    path = tmp_path / "ext.json"
    run_cases(
        cases, path, set_name="external", model="m", runs_on="this machine",
        review=Fake([_opinion("m", problems=(SecondLook.CONFIRMED, SecondLook.REJECTED)), _opinion("m")]),
        commit="abc", say=lambda text: None,
    )
    text = summary([path], None)
    assert "shown problems per change: 0.50 (1 over 2 changes)" in text
    assert "external changes (2): shown problem 1, no problem 1, no clear answer 0, failed 0, not run 0" in text
    assert "bug named" not in text


def test_an_unreadable_review_is_not_a_clean_one(tmp_path: Path) -> None:
    folder = tmp_path / "ext"
    folder.mkdir()
    diff = "diff --git a/a.py b/a.py\n--- a/a.py\n+++ b/a.py\n@@ -1 +1 @@\n-x = 1\n+x = 2\n"
    for name in ("one", "two"):
        (folder / f"{name}.diff").write_text(diff, encoding="utf-8")
    path = tmp_path / "ext.json"
    unreadable = _opinion("m", left_out=(LeftOutReason.UNREADABLE,))
    run_cases(
        opinion.external_case_list(folder), path, set_name="external", model="m", runs_on="this machine",
        review=Fake([unreadable, RuntimeError("stopped")]), commit="abc", say=lambda text: None,
    )
    text = summary([path], None)
    assert text.startswith("INCOMPLETE: 1 of 2 reviewed\n")
    assert "external changes (2): shown problem 0, no problem 0, no clear answer 1, failed 1, not run 0" in text



def test_the_case_fingerprint_covers_the_bug_sentence_and_the_labels() -> None:
    base = _opinion(changes=(("same text", True),), problems=(SecondLook.CONFIRMED,)).model_dump(mode="json")
    relabelled = json.loads(json.dumps(base))
    relabelled["changes"][0]["labels"] = ["E2"]
    moved = json.loads(json.dumps(base))
    moved["problems"][0]["labels"] = ["E2"]

    first = opinion._case_fingerprint("a-bug", "A bug.", base)

    assert opinion._case_fingerprint("a-bug", "A bug.", json.loads(json.dumps(base))) == first
    assert opinion._case_fingerprint("a-bug", "Another bug.", base) != first
    assert opinion._case_fingerprint("a-bug", "A bug.", relabelled) != first
    assert opinion._case_fingerprint("a-bug", "A bug.", moved) != first


def test_a_key_entry_without_a_fingerprint_never_matches(tmp_path: Path) -> None:
    path = _hand_made_run(tmp_path, expected={"bug": 3, "fine": 4})
    out = tmp_path / "labels"
    out.mkdir()
    key = {"set": "holdout", "model": "m"}
    (out / "key.json").write_text(json.dumps({
        "cases": {"c001": {**key, "case": "a-bug"}, "c002": {**key, "case": "not-a-case"}},
        "lines": {"l001": {**key, "case": "a-fine", "index": 5}},
    }), encoding="utf-8")
    (out / "case-labels.json").write_text(json.dumps({
        "c001": {"change_names_bug": True, "problem_names_bug": True},
        "c002": {"change_names_bug": True, "problem_names_bug": True},
    }), encoding="utf-8")
    (out / "line-labels.json").write_text(json.dumps({"l001": "correct"}), encoding="utf-8")

    text = summary([path], out)

    assert 'bug named in a "what changed" line: not labelled' in text
    assert "correct lines: not labelled" in text
