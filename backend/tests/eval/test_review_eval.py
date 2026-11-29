"""Tests for the review-check measurement: planted cases and history."""

import json
from pathlib import Path

from app.review.git import StagedPath
from eval.review.history import (
    HistoryResult,
    exclusion_pathspecs,
    false_alarms_per_commit,
    run_history,
)
from eval.review.planted import PLANTED, run_planted

CHECK_IDS = (
    "RIP-S1",
    "RIP-S2",
    "RIP-S3",
    "RIP-T1",
    "RIP-T2",
    "RIP-T3",
    "RIP-T4",
    "RIP-E1",
    "RIP-E2",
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


def test_history_runs_on_this_repository() -> None:
    result = run_history(REPO_ROOT, limit=5)
    assert result.commit_count == 5
    assert len(result.commits) == 5
    assert all(commit.seconds >= 0 for commit in result.commits)
    assert result.max_seconds >= result.median_seconds >= 0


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
    from app.review.git import run_git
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
