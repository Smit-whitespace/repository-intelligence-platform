"""Tests for the support sample: draw, owner labelling and the report."""

import io
import json
from pathlib import Path

import pytest

from eval import citations
from eval.citations import (
    MAX_DISAGREEMENTS,
    MAX_PER_ANSWER,
    OWNER_PER_MODEL,
    SAMPLE_PER_MODEL,
    label,
    report,
    sample,
)

SNAPSHOT_FILE = "".join(f"line {number}\n" for number in range(1, 31))


@pytest.fixture
def snapshot(tmp_path: Path) -> Path:
    root = tmp_path / "snapshot"
    (root / "src").mkdir(parents=True)
    (root / "src" / "a.py").write_bytes(SNAPSHOT_FILE.encode("utf-8"))
    return root


def _claim(text: str, status: str = "cited", labels: list[str] | None = None) -> dict:
    return {
        "text": text,
        "status": status,
        "reason": None if status == "cited" else "missing",
        "labels": ["E1"] if labels is None else labels,
    }


def _answers_file(
    directory: Path,
    name: str,
    model: str,
    answers: list[list[dict]],
    excerpts: dict | None = None,
) -> Path:
    excerpts = excerpts or {
        "E1": {"path": "src/a.py", "start_line": 2, "end_line": 4, "status": "valid"},
    }
    path = directory / name
    path.write_text(
        json.dumps(
            {
                "kind": "answers",
                "model": model,
                "answers": [
                    {"query": f"Question {index}?", "claims": claims, "excerpts": excerpts}
                    for index, claims in enumerate(answers)
                ],
            },
        ),
        encoding="utf-8",
    )
    return path


def _many(model: str, directory: Path, answers: int = 30, per_answer: int = 3) -> Path:
    return _answers_file(
        directory,
        f"{model.replace('/', '_')}.json",
        model,
        [
            [_claim(f"Claim {a}.{c} [E1]") for c in range(per_answer)]
            for a in range(answers)
        ],
    )


def _sample(tmp_path: Path, snapshot: Path, *runs: Path) -> list[dict]:
    work = tmp_path / "work"
    sample(work, list(runs), snapshot)
    return json.loads((work / "sample.json").read_text(encoding="utf-8"))


class TestSample:
    def test_the_same_seed_gives_the_same_sample(self, tmp_path, snapshot) -> None:
        run = _many("a/one", tmp_path)

        first = _sample(tmp_path, snapshot, run)
        (tmp_path / "work" / "sample.json").unlink()
        second = _sample(tmp_path, snapshot, run)

        assert first == second
        assert len(first) == SAMPLE_PER_MODEL

    def test_each_run_file_gets_its_own_fifty(self, tmp_path, snapshot) -> None:
        items = _sample(
            tmp_path,
            snapshot,
            _many("a/one", tmp_path),
            _many("b/two", tmp_path),
        )

        assert sorted({item["model"] for item in items}) == ["a/one", "b/two"]
        assert sum(item["model"] == "a/one" for item in items) == SAMPLE_PER_MODEL
        assert sum(item["model"] == "b/two" for item in items) == SAMPLE_PER_MODEL
        assert len({item["id"] for item in items}) == 2 * SAMPLE_PER_MODEL

    def test_only_cited_claims_are_drawn(self, tmp_path, snapshot) -> None:
        run = _answers_file(
            tmp_path,
            "m.json",
            "a/one",
            [[_claim("Cited one. [E1]"), _claim("Not cited.", "unverified", [])]],
        )

        items = _sample(tmp_path, snapshot, run)

        assert [item["claim"] for item in items] == ["Cited one."]

    def test_stale_excerpts_are_left_out_of_the_code(self, tmp_path, snapshot) -> None:
        run = _answers_file(
            tmp_path,
            "m.json",
            "a/one",
            [[_claim("Both labels. [E1][E2]")]],
            excerpts={
                "E1": {"path": "src/a.py", "start_line": 2, "end_line": 3, "status": "valid"},
                "E2": {"path": "src/a.py", "start_line": 10, "end_line": 12, "status": "stale"},
            },
        )

        (item,) = _sample(tmp_path, snapshot, run)

        assert item["code"] == [
            {"path": "src/a.py", "start_line": 2, "end_line": 3, "text": "line 2\nline 3\n"},
        ]

    def test_the_claim_has_no_labels_and_the_question_is_kept(
        self, tmp_path, snapshot
    ) -> None:
        run = _answers_file(tmp_path, "m.json", "a/one", [[_claim("It runs. [E1]")]])

        (item,) = _sample(tmp_path, snapshot, run)

        assert item["claim"] == "It runs."
        assert item["question"] == "Question 0?"
        assert set(item) == {"id", "model", "question", "claim", "code"}

    def test_one_answer_cannot_dominate(self, tmp_path, snapshot) -> None:
        # One stuck answer with 149 claims, and 19 answers with 1 claim each.
        stuck = [_claim(f"Stuck {n}. [E1]") for n in range(149)]
        others = [[_claim(f"Other {n}. [E1]")] for n in range(19)]
        run = _answers_file(tmp_path, "m.json", "a/one", [stuck, *others])

        items = _sample(tmp_path, snapshot, run)

        from_stuck = [item for item in items if item["claim"].startswith("Stuck")]
        assert MAX_PER_ANSWER == 3
        assert len(from_stuck) <= MAX_PER_ANSWER
        assert len(items) == MAX_PER_ANSWER + 19

    def test_fewer_than_fifty_takes_all_and_says_so(
        self, tmp_path, snapshot, capsys
    ) -> None:
        run = _answers_file(
            tmp_path, "m.json", "a/one", [[_claim("One. [E1]"), _claim("Two. [E1]")]]
        )

        items = _sample(tmp_path, snapshot, run)

        assert len(items) == 2
        assert "only 2" in capsys.readouterr().out

    def test_it_will_not_overwrite_an_existing_sample(self, tmp_path, snapshot) -> None:
        run = _many("a/one", tmp_path, answers=3)
        work = tmp_path / "work"
        work.mkdir()
        (work / "sample.json").write_text("[]", encoding="utf-8")

        with pytest.raises(SystemExit):
            sample(work, [run], snapshot)

        assert (work / "sample.json").read_text(encoding="utf-8") == "[]"

    def test_a_claim_whose_code_cannot_be_read_is_skipped(self, tmp_path, snapshot) -> None:
        run = _answers_file(
            tmp_path,
            "m.json",
            "a/one",
            [[_claim("Gone. [E1]")], [_claim("Here. [E2]", labels=["E2"])]],
            excerpts={
                "E1": {"path": "src/missing.py", "start_line": 1, "end_line": 2, "status": "valid"},
                "E2": {"path": "src/a.py", "start_line": 1, "end_line": 1, "status": "valid"},
            },
        )

        items = _sample(tmp_path, snapshot, run)

        assert [item["claim"] for item in items] == ["Here."]


def _prepare(tmp_path: Path, snapshot: Path) -> Path:
    """A sample of two models, 50 each, and a work directory."""

    _sample(tmp_path, snapshot, _many("a/one", tmp_path), _many("b/two", tmp_path))
    return tmp_path / "work"


def _asker(answers: list[str], asked: list[str] | None = None):
    remaining = iter(answers)

    def ask(prompt: str) -> str:
        if asked is not None:
            asked.append(prompt)
        try:
            return next(remaining)
        except StopIteration:
            raise EOFError from None

    return ask


class TestLabel:
    def test_it_asks_for_fifteen_per_model_and_resumes_after_q(
        self, tmp_path, snapshot
    ) -> None:
        work = _prepare(tmp_path, snapshot)
        # Claude's labels exist but are not valid JSON: label must never read them.
        (work / "claude.json").write_text("{not json", encoding="utf-8")

        out = io.StringIO()
        label(work, ask=_asker(["y", "n", "y", "q"]), out=out)

        owner = json.loads((work / "owner.json").read_text(encoding="utf-8"))
        assert len(owner) == 3
        assert set(owner.values()) <= {"supports", "does_not_support"}
        assert list(owner.values()).count("does_not_support") == 1

        out = io.StringIO()
        label(work, ask=_asker(["y"] * 100), out=out)

        owner = json.loads((work / "owner.json").read_text(encoding="utf-8"))
        assert len(owner) == 2 * OWNER_PER_MODEL
        assert "[4 of 30]" in out.getvalue()
        assert "[1 of 30]" not in out.getvalue()

    def test_the_owner_sees_no_model_and_no_claude_label(self, tmp_path, snapshot) -> None:
        work = _prepare(tmp_path, snapshot)
        claude = {item["id"]: "does_not_support" for item in _read(work, "sample.json")}
        (work / "claude.json").write_text(json.dumps(claude), encoding="utf-8")

        out = io.StringIO()
        label(work, ask=_asker(["y"] * 30), out=out)

        shown = out.getvalue()
        assert "a/one" not in shown and "b/two" not in shown
        assert "does_not_support" not in shown
        assert "Question" in shown and "Claim" in shown
        assert "src/a.py:2-4" in shown
        assert "   2 | line 2" in shown

    def test_another_key_asks_again(self, tmp_path, snapshot) -> None:
        work = _prepare(tmp_path, snapshot)
        asked: list[str] = []
        out = io.StringIO()

        label(work, ask=_asker(["x", "", "yes please", "q"], asked), out=out)

        assert len(asked) == 4
        assert not (work / "owner.json").exists() or _read(work, "owner.json") == {}
        assert out.getvalue().count("Please type y, n or q.") == 3

    def test_it_is_safe_on_a_console_that_is_not_utf8(self, tmp_path, snapshot) -> None:
        work = tmp_path / "work"
        run = _answers_file(
            tmp_path,
            "m.json",
            "a/one",
            [[_claim("It prints ✓ and é. [E1]")]],
            excerpts={
                "E1": {"path": "src/a.py", "start_line": 1, "end_line": 1, "status": "valid"},
            },
        )
        (snapshot / "src" / "a.py").write_text("print('✓')\n", encoding="utf-8")
        sample(work, [run], snapshot)

        raw = io.BytesIO()
        out = io.TextIOWrapper(raw, encoding="ascii", errors="strict", write_through=True)

        label(work, ask=_asker(["y"]), out=out)

        assert "It prints" in raw.getvalue().decode("ascii")
        assert _read(work, "owner.json")

    def test_the_same_questions_come_up_every_time(self, tmp_path, snapshot) -> None:
        work = _prepare(tmp_path, snapshot)

        label(work, ask=_asker(["y"] * 30), out=io.StringIO())
        first = list(_read(work, "owner.json"))
        (work / "owner.json").unlink()
        label(work, ask=_asker(["y"] * 30), out=io.StringIO())

        assert list(_read(work, "owner.json")) == first
        assert len(first) == 30


def _read(work: Path, name: str):
    return json.loads((work / name).read_text(encoding="utf-8"))


def _label_everything(
    work: Path,
    disagreements: int,
    claude_unsupported: dict[str, int] | None = None,
) -> None:
    """Claude supports everything except what ``claude_unsupported`` asks for;
    the owner checks 30 and disagrees with Claude on ``disagreements`` of them."""

    items = _read(work, "sample.json")
    claude = {item["id"]: "supports" for item in items}

    for model, count in (claude_unsupported or {}).items():
        ids = [item["id"] for item in items if item["model"] == model][:count]
        claude.update({id_: "does_not_support" for id_ in ids})

    label(work, ask=_asker(["y"] * 30), out=io.StringIO())

    owner = {id_: claude[id_] for id_ in _read(work, "owner.json")}

    for id_ in list(owner)[:disagreements]:
        owner[id_] = "does_not_support" if claude[id_] == "supports" else "supports"

    (work / "claude.json").write_text(json.dumps(claude), encoding="utf-8")
    (work / "owner.json").write_text(json.dumps(owner), encoding="utf-8")


class TestReport:
    def test_six_disagreements_still_publish_two_runs(
        self, tmp_path, snapshot, capsys
    ) -> None:
        work = _prepare(tmp_path, snapshot)
        _label_everything(work, MAX_DISAGREEMENTS, {"a/one": 10})
        runs = tmp_path / "runs"

        assert report(work, runs) is True

        saved = sorted(runs.glob("citations-*.json"))
        assert len(saved) == 2

        records = {
            record["model"]: record
            for record in (json.loads(p.read_text(encoding="utf-8")) for p in saved)
        }
        assert set(records) == {"a/one", "b/two"}
        assert all(record["kind"] == "citations" for record in records.values())

        one = records["a/one"]["summary"]
        assert one["unsupported"] == pytest.approx(10 / 50)
        assert one["labelled"] == 50
        assert one["owner_checked"] == OWNER_PER_MODEL

        disagreed = sum(r["summary"]["owner_disagreed"] for r in records.values())
        assert disagreed == MAX_DISAGREEMENTS

        printed = capsys.readouterr().out
        assert "a/one" in printed and "20%" in printed
        assert "6 of 30" in printed

    def test_seven_disagreements_publish_nothing(self, tmp_path, snapshot, capsys) -> None:
        work = _prepare(tmp_path, snapshot)
        _label_everything(work, MAX_DISAGREEMENTS + 1)
        runs = tmp_path / "runs"

        assert report(work, runs) is False

        assert not runs.exists() or not list(runs.glob("*.json"))
        assert "Not published:" in capsys.readouterr().out

    def test_missing_labels_are_an_error_that_counts_them(self, tmp_path, snapshot) -> None:
        work = _prepare(tmp_path, snapshot)
        _label_everything(work, 0)

        claude = _read(work, "claude.json")
        for id_ in list(claude)[:4]:
            del claude[id_]
        (work / "claude.json").write_text(json.dumps(claude), encoding="utf-8")

        with pytest.raises(SystemExit) as error:
            report(work, tmp_path / "runs")

        assert "4" in str(error.value)
        assert not (tmp_path / "runs").exists()

    def test_missing_owner_labels_are_counted_too(self, tmp_path, snapshot) -> None:
        work = _prepare(tmp_path, snapshot)
        _label_everything(work, 0)

        owner = _read(work, "owner.json")
        for id_ in list(owner)[:3]:
            del owner[id_]
        (work / "owner.json").write_text(json.dumps(owner), encoding="utf-8")

        with pytest.raises(SystemExit) as error:
            report(work, tmp_path / "runs")

        assert "3" in str(error.value)


def test_main_dispatches_subcommands(tmp_path, snapshot) -> None:
    run = _many("a/one", tmp_path, answers=2)
    work = tmp_path / "work"

    citations.main(
        ["sample", "--dir", str(work), "--answers", str(run), "--root", str(snapshot)],
    )

    assert (work / "sample.json").exists()


def test_an_interrupted_write_leaves_the_previous_owner_labels(
    tmp_path, snapshot, monkeypatch
) -> None:
    work = _prepare(tmp_path, snapshot)
    first = _owner_first(work)
    previous = json.dumps({first: "supports"})
    (work / "owner.json").write_text(previous, encoding="utf-8")

    def interrupted(*args, **kwargs):
        raise KeyboardInterrupt

    monkeypatch.setattr(citations.os, "replace", interrupted)

    with pytest.raises(KeyboardInterrupt):
        label(work, ask=_asker(["y"]), out=io.StringIO())

    assert (work / "owner.json").read_text(encoding="utf-8") == previous


def _owner_first(work: Path) -> str:
    return citations._owner_ids(_read(work, "sample.json"))[0]


def test_a_claim_with_one_unreadable_excerpt_is_skipped_and_counted(
    tmp_path, snapshot, capsys
) -> None:
    run = _answers_file(
        tmp_path,
        "m.json",
        "a/one",
        [
            [_claim("Half. [E1][E2]", labels=["E1", "E2"])],
            [_claim("Whole. [E1]", labels=["E1"])],
        ],
        excerpts={
            "E1": {"path": "src/a.py", "start_line": 1, "end_line": 2, "status": "valid"},
            "E2": {"path": "src/a.py", "start_line": 28, "end_line": 40, "status": "valid"},
        },
    )
    # E2 reaches past the end of the file; E1 alone is fine for the second claim.
    items = _sample(tmp_path, snapshot, run)

    assert [item["claim"] for item in items] == ["Whole."]
    assert "skipped 1" in capsys.readouterr().out


@pytest.mark.parametrize("bad", ["unsupported", "Supports", True, None])
def test_a_label_that_is_not_one_of_the_two_is_rejected(tmp_path, snapshot, bad) -> None:
    work = _prepare(tmp_path, snapshot)
    _label_everything(work, 0)

    claude = _read(work, "claude.json")
    victim = next(iter(claude))
    claude[victim] = bad
    (work / "claude.json").write_text(json.dumps(claude), encoding="utf-8")

    with pytest.raises(SystemExit) as error:
        report(work, tmp_path / "runs")

    assert victim in str(error.value)
    assert repr(bad) in str(error.value) or str(bad) in str(error.value)
    assert not (tmp_path / "runs").exists()
