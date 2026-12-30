"""Tests for the review-check measurement: planted cases and history."""

import json
from pathlib import Path

import pytest

from app.review.git import StagedPath, run_git
from eval.review import history
from eval.review.history import (
    CommitResult,
    HistoryFinding,
    HistoryResult,
    exclusion_pathspecs,
    false_alarms_per_commit,
    run_history,
    unlabelled,
)
from eval.review.planted import PLANTED, run_planted

CHECK_IDS = (
    "RIP-S1",
    "RIP-S2",
    "RIP-S3",
    "RIP-S4",
    "RIP-B1",
    "RIP-B2",
    "RIP-B3",
    "RIP-T1",
    "RIP-T2",
    "RIP-T3",
    "RIP-T4",
    "RIP-E1",
    "RIP-E2",
    "RIP-G1",
)
REPO_ROOT = Path(__file__).resolve().parents[3]


def test_every_check_has_planted_and_clean_case() -> None:
    for check_id in CHECK_IDS:
        assert any(check_id in case.expect for case in PLANTED), check_id
        assert any(
            case.name.endswith("-clean")
            and check_id not in case.expect
            and case.resembles == check_id
            for case in PLANTED
        ), check_id


def test_import_rules_have_cases_in_both_languages() -> None:
    names = {case.name for case in PLANTED}
    for number in (1, 2, 3):
        for language in ("python", "typescript"):
            assert {f"b{number}-{language}", f"b{number}-{language}-clean"} <= names


def test_removed_names_have_cases_in_both_languages() -> None:
    names = {case.name for case in PLANTED}
    for language in ("python", "typescript"):
        assert {f"g1-{language}", f"g1-{language}-moved", f"g1-{language}-clean"} <= names


def test_required_named_cases_exist() -> None:
    names = {case.name for case in PLANTED}
    for required in (
        "owner-story-one-commit",
        "owner-story-two-commits",
        "env-dist-one-commit",
        "pathspec-commit",
        "t1-pytest-skip-call",
        "t1-it-todo",
        "e1-noqa-no-space",
        "e1-type-ignore-no-space",
        "s3-renamed-env",
        "note-mismatched-id",
    ):
        assert required in names, required


def test_planted_recall_is_complete() -> None:
    result = run_planted()
    assert result.failures == ()
    assert result.recall == 1.0
    assert result.cases == len(PLANTED)


_IDENT = ["-c", "user.name=t", "-c", "user.email=t@example.invalid", "-c", "core.autocrlf=false"]


def _commit(repo: Path, message: str) -> str:
    run_git(repo, ["add", "-A"])
    run_git(repo, [*_IDENT, "commit", "-q", "-m", message])
    return run_git(repo, ["rev-parse", "HEAD"]).strip()[:12]


def _write(repo: Path, name: str, text: str) -> None:
    (repo / name).parent.mkdir(parents=True, exist_ok=True)
    (repo / name).write_text(text, encoding="utf-8", newline="\n")


def test_history_runs_on_a_temporary_repository(tmp_path: Path) -> None:
    run_git(tmp_path, ["init", "-q"])
    for number in range(6):
        _write(tmp_path, f"backend/app/m{number}.py", f"VALUE = {number}\n")
        _commit(tmp_path, f"commit {number}")

    result = run_history(tmp_path, limit=5)

    assert result.commit_count == 5
    assert len(result.commits) == 5
    assert all(commit.seconds >= 0 for commit in result.commits)
    assert result.max_seconds >= result.median_seconds >= 0


CANARY = "canary-" + "Qw7Zk2Lm9Xv4Bn8R"


def test_history_never_requests_secret_path_content(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    run_git(tmp_path, ["init", "-q"])
    _write(tmp_path, ".env", f"TOKEN_VALUE={CANARY}\n")
    _write(tmp_path, "backend/app/a.py", "A = 1\n")
    root = _commit(tmp_path, "root adds .env")
    run_git(tmp_path, ["mv", ".env", "notes.txt"])
    renamed = _commit(tmp_path, "rename .env")
    _write(tmp_path, ".env", f"TOKEN_VALUE={CANARY}\nMORE=1\n")
    readded = _commit(tmp_path, "add .env again")
    _write(tmp_path, ".env", f"TOKEN_VALUE={CANARY}\nMORE=2\n")
    _write(tmp_path, "other.txt", f"TOKEN_VALUE={CANARY}\nMORE=1\n")
    copied = _commit(tmp_path, "modify .env and copy it")

    calls: list[tuple[list[str], str]] = []

    def spy(repo: Path, args: list[str]) -> str:
        output = run_git(repo, args)
        calls.append((args, output))
        return output

    monkeypatch.setattr(history, "run_git", spy)

    result = run_history(tmp_path)

    assert result.commit_count == 4
    assert all(CANARY not in output for _, output in calls)
    assert all(CANARY not in finding.message for _, finding in result.findings)

    expected = {
        root: {".env"},
        renamed: {".env", "notes.txt"},
        readded: {".env"},
        copied: {".env"},
    }
    for sha, required in expected.items():
        content_calls = [
            args
            for args, _ in calls
            if "-p" in args and args[2 if args[0] == "diff" else 4].startswith(sha)
        ]
        assert len(content_calls) == 1, sha
        excluded = {
            part.removeprefix(":(exclude,literal)")
            for part in content_calls[0]
            if part.startswith(":(exclude,literal)")
        }
        assert required <= excluded, (sha, excluded)
        assert "--" in content_calls[0]


def test_history_excludes_secret_paths_including_rename_sources() -> None:
    specs = exclusion_pathspecs(
        [
            StagedPath("app.py", "M", None),
            StagedPath("config.txt", "R100", ".env"),
            StagedPath(".env.local", "A", None),
        ]
    )
    assert specs == [
        ":(exclude,literal)config.txt",
        ":(exclude,literal).env",
        ":(exclude,literal).env.local",
    ]


def test_false_alarms_use_hand_labels() -> None:
    result = HistoryResult(commits=(), limit=2)
    assert false_alarms_per_commit(result, {}) is None

    labelled = json.loads(
        (REPO_ROOT / "backend/eval/review/history_labels.json").read_text("utf-8")
    )
    assert set(labelled) == {"labels", "notes"}
    for commit, findings in labelled["labels"].items():
        assert set(findings.values()) <= {"real", "false"}
        assert set(labelled["notes"][commit]) == set(findings)


def test_history_reads_the_root_commit_and_skips_secret_files(tmp_path: Path) -> None:
    from eval.review.planted import SK

    run_git(tmp_path, ["init", "-q"])
    (tmp_path / "backend/tests").mkdir(parents=True)
    (tmp_path / "backend/tests/test_a.py").write_text(f'KEY = "{SK}"\n', encoding="utf-8")
    (tmp_path / ".env").write_text("FLAG=1\n", encoding="utf-8")
    run_git(tmp_path, ["add", "-A"])
    run_git(
        tmp_path,
        ["-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "-q", "-m", "root"],
    )

    result = run_history(tmp_path)

    assert result.commit_count == 1
    assert result.counts_by_check == {"RIP-S1": 1, "RIP-S3": 1}
    assert all(SK not in f.message for _, f in result.findings)


def test_unlabelled_findings_are_detected() -> None:
    def finding(key: str) -> HistoryFinding:
        return HistoryFinding(key, "RIP-T1", "backend/tests/test_a.py", 3, "added", "m")

    result = HistoryResult(
        commits=(
            CommitResult("aaa", 0.0, (finding("k1"), finding("k2"))),
            CommitResult("bbb", 0.0, (finding("k1"),)),
        ),
        limit=2,
    )
    labels = {"aaa": {"k1": "real"}, "stale": {"k9": "false"}}

    missing = [(sha, f.key) for sha, f in unlabelled(result, labels)]

    assert missing == [("aaa", "k2"), ("bbb", "k1")]
    assert unlabelled(result, {"aaa": {"k1": "real", "k2": "false"}, "bbb": {"k1": "real"}}) == []


def test_a_crashed_check_stops_the_measurement(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.review import engine

    def explode(*args: object, **kwargs: object) -> None:
        raise ValueError("boom")

    monkeypatch.setattr(engine, "check_weakening", explode)

    with pytest.raises(RuntimeError, match=r"weakened tests and errors \(ValueError\)"):
        run_planted(PLANTED[:1])
