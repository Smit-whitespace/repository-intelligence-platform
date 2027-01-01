import subprocess
from collections.abc import Callable
from pathlib import Path

import pytest

from app.review.paths import ONLY_IN_RIP


def git(repo: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True)


def stage_entry(repo: Path, mode: str, path: str, target: str = "x") -> None:
    """Stage a link (120000) or a submodule (160000) without making one on disk,
    which Windows allows only some accounts to do."""

    git(repo, "update-index", "--add", "--cacheinfo", f"{mode},{_blob(repo, target)},{path}")


CONFLICTS = {"UU": "123", "AA": "23", "DU": "13", "UD": "12", "AU": "2", "UA": "3", "DD": "1"}
"""Each kind of merge conflict, as ``git status`` names it, and the versions the
index then holds: 1 is the common one, 2 is ours (also in HEAD) and 3 is theirs."""


def commit_and_conflict(repo: Path, kind: str, path: str, text: str) -> None:
    """Commit what is staged, with ``path`` only if it is ours, and leave ``path``
    in a conflict."""

    if "2" not in CONFLICTS[kind]:
        git(repo, "rm", "-q", "--cached", path)
    git(repo, "commit", "-qm", "ours", "--no-verify")
    git(repo, "rm", "-q", "--cached", "--ignore-unmatch", path)
    entries = [
        f"100644 {_blob(repo, f'{text}# version {stage}')} {stage}\t{path}\n"
        for stage in CONFLICTS[kind]
    ]
    subprocess.run(
        ["git", "-C", str(repo), "update-index", "--index-info"],
        input="".join(entries).encode(),
        check=True,
        capture_output=True,
    )
    status = subprocess.run(
        ["git", "-C", str(repo), "status", "--porcelain", "--", path],
        check=True,
        capture_output=True,
    )
    assert status.stdout.decode().startswith(f"{kind} ")


def make_rip(stage: Callable[[dict[str, str]], None]) -> None:
    """Stage the files that tell RIP's own repository from others."""

    stage(dict.fromkeys(ONLY_IN_RIP, ""))


def _blob(repo: Path, text: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), "hash-object", "-w", "--stdin"],
        input=text.encode(),
        check=True,
        capture_output=True,
    ).stdout.decode().strip()


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    path = tmp_path / "repo"
    path.mkdir()
    git(path, "init", "-q")
    git(path, "config", "user.name", "Test")
    git(path, "config", "user.email", "test@example.com")
    return path


@pytest.fixture
def stage(repo: Path) -> Callable[[dict[str, str]], None]:
    def _stage(files: dict[str, str]) -> None:
        for name, content in files.items():
            target = repo / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(content, encoding="utf-8")
            git(repo, "add", name)

    return _stage
