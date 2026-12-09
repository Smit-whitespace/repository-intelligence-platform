import json
import os
import subprocess
from pathlib import Path
from typing import Any

import pytest

from app.review import git as review_git
from app.review.git import (
    GitError,
    StagedPath,
    hooks_dir,
    list_staged,
    read_staged_file,
    repo_root,
    run_git,
    staged_diff,
)


def _git(repo: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True)


@pytest.fixture
def git_repo(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q")
    _git(repo, "config", "user.name", "Test")
    _git(repo, "config", "user.email", "test@example.com")
    return repo


def test_unborn_head_lists_and_diffs(git_repo: Path) -> None:
    (git_repo / "a.py").write_text("print(1)\n", encoding="utf-8")
    _git(git_repo, "add", "a.py")

    assert list_staged(git_repo) == [StagedPath("a.py", "A", None)]
    assert "+print(1)" in staged_diff(git_repo, [])


def test_rename_carries_old_path(git_repo: Path) -> None:
    (git_repo / "a.py").write_text("x = 1\ny = 2\nz = 3\n" * 5, encoding="utf-8")
    _git(git_repo, "add", "a.py")
    _git(git_repo, "commit", "-q", "-m", "init")
    _git(git_repo, "mv", "a.py", "b.py")

    [entry] = list_staged(git_repo)
    assert entry.path == "b.py"
    assert entry.old_path == "a.py"
    assert entry.status.startswith("R")


def test_secret_content_never_requested(
    git_repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (git_repo / ".env").write_text("KEY=RIP_CANARY_9f3b7c\n", encoding="utf-8")
    (git_repo / "app.py").write_text("print(2)\n", encoding="utf-8")
    _git(git_repo, "add", ".env", "app.py")

    seen: list[bytes] = []
    real_run = subprocess.run

    def recording(*args: Any, **kwargs: Any) -> Any:
        result = real_run(*args, **kwargs)
        seen.append(result.stdout)
        return result

    monkeypatch.setattr(review_git.subprocess, "run", recording)

    staged = list_staged(git_repo)
    diff = staged_diff(git_repo, [".env"])

    assert ".env" in [entry.path for entry in staged]
    assert "+print(2)" in diff
    assert seen
    assert all(b"RIP_CANARY_9f3b7c" not in out for out in seen)


@pytest.mark.parametrize(
    "path",
    [".env", "keys/server.pem", "0:.env", "1:.env", "2:.env", "/x", "sub/../.env"],
)
def test_read_staged_file_refuses_secret_paths(
    git_repo: Path, monkeypatch: pytest.MonkeyPatch, path: str
) -> None:
    def forbidden(*args: Any, **kwargs: Any) -> Any:
        raise AssertionError("git must not be called")

    monkeypatch.setattr(review_git.subprocess, "run", forbidden)

    with pytest.raises(GitError):
        read_staged_file(git_repo, path)


def test_read_staged_file_reads_example(git_repo: Path) -> None:
    (git_repo / ".env.example").write_text("KEY=\n", encoding="utf-8")
    _git(git_repo, "add", ".env.example")

    assert read_staged_file(git_repo, ".env.example") == "KEY=\n"


def test_repo_config_cannot_run_commands(git_repo: Path, tmp_path: Path) -> None:
    ext_marker = tmp_path / "ext_ran"
    fsm_marker = tmp_path / "fsm_ran"
    for name, marker in (("ext", ext_marker), ("fsm", fsm_marker)):
        script = tmp_path / f"{name}.sh"
        script.write_text(f"#!/bin/sh\ntouch '{marker.as_posix()}'\n", encoding="utf-8")
    _git(git_repo, "config", "diff.external", (tmp_path / "ext.sh").as_posix())
    _git(git_repo, "config", "core.fsmonitor", (tmp_path / "fsm.sh").as_posix())
    (git_repo / "a.py").write_text("print(1)\n", encoding="utf-8")
    _git(git_repo, "add", "a.py")
    (git_repo / "a.py").write_text("print(1)\nprint(2)\n", encoding="utf-8")
    _git(git_repo, "add", "a.py")
    # The test's own git calls may run the hooks; only RIP's calls matter.
    ext_marker.unlink(missing_ok=True)
    fsm_marker.unlink(missing_ok=True)

    staged_diff(git_repo, [])
    list_staged(git_repo)

    assert not ext_marker.exists()
    assert not fsm_marker.exists()


def test_paths_with_spaces_and_unicode(git_repo: Path) -> None:
    folder = git_repo / "dir with space"
    folder.mkdir()
    (folder / "tëst file.py").write_text("x = 1\n", encoding="utf-8")
    _git(git_repo, "add", "-A")

    assert [e.path for e in list_staged(git_repo)] == ["dir with space/tëst file.py"]


def test_git_index_file_respected(
    git_repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (git_repo / "main_index.py").write_text("a = 1\n", encoding="utf-8")
    _git(git_repo, "add", "main_index.py")
    (git_repo / "other.py").write_text("b = 2\n", encoding="utf-8")

    monkeypatch.setenv("GIT_INDEX_FILE", str(tmp_path / "second_index"))
    _git(git_repo, "add", "other.py")

    assert [e.path for e in list_staged(git_repo)] == ["other.py"]


def test_not_a_repository(tmp_path: Path) -> None:
    with pytest.raises(GitError, match="not a git repository"):
        repo_root(tmp_path)


def test_repo_root_and_hooks_dir(git_repo: Path) -> None:
    sub = git_repo / "sub"
    sub.mkdir()

    assert repo_root(sub).resolve() == git_repo.resolve()
    assert hooks_dir(git_repo).resolve() == (git_repo / ".git" / "hooks").resolve()


def test_missing_git_executable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def missing(*args: Any, **kwargs: Any) -> Any:
        raise FileNotFoundError("git")

    monkeypatch.setattr(review_git.subprocess, "run", missing)

    with pytest.raises(GitError, match="git was not found on PATH"):
        run_git(tmp_path, ["status"])


def test_os_error_starting_git_is_a_git_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def denied(*args: Any, **kwargs: Any) -> Any:
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr(review_git.subprocess, "run", denied)

    with pytest.raises(GitError, match="PermissionError"):
        run_git(tmp_path, ["status"])


@pytest.mark.parametrize(
    "output",
    ["M\0", "R100\0old.py\0", "C75\0old.py\0\0", "A\0\0"],
    ids=["missing-path", "rename-missing-new", "copy-empty-new", "empty-path"],
)
def test_malformed_name_status_is_a_git_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, output: str
) -> None:
    monkeypatch.setattr(review_git, "run_git", lambda repo, args: output)

    with pytest.raises(GitError, match="unexpected format"):
        list_staged(tmp_path)


GIT_REPOSITORY_VARIABLES = (
    "GIT_DIR",
    "GIT_WORK_TREE",
    "GIT_INDEX_FILE",
    "GIT_COMMON_DIR",
    "GIT_OBJECT_DIRECTORY",
    "GIT_ALTERNATE_OBJECT_DIRECTORIES",
    "GIT_NAMESPACE",
    "GIT_PREFIX",
)


def test_a_long_running_process_forgets_the_repository_variables(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.review.git import forget_repository_variables

    for name in GIT_REPOSITORY_VARIABLES:
        monkeypatch.setenv(name, "somewhere")
    monkeypatch.setenv("GIT_OPTIONAL_LOCKS", "0")

    forget_repository_variables()

    for name in GIT_REPOSITORY_VARIABLES:
        assert name not in os.environ
    assert os.environ["GIT_OPTIONAL_LOCKS"] == "0"  # only the repository ones go


def test_the_command_still_honours_the_index_of_git_commit_a(
    git_repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture[str]
) -> None:
    from app.cli import main

    (git_repo / "other.py").write_text("b = 2\n", encoding="utf-8")
    monkeypatch.setenv("GIT_INDEX_FILE", str(tmp_path / "second_index"))
    _git(git_repo, "add", "other.py")
    monkeypatch.chdir(git_repo)

    assert main(["review", "--staged", "--json"]) == 0

    assert json.loads(capfd.readouterr().out)["checked_files"] == 1
