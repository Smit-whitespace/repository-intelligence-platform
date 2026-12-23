import subprocess
from collections.abc import Callable
from pathlib import Path

import pytest


def git(repo: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True)


def stage_entry(repo: Path, mode: str, path: str, target: str = "x") -> None:
    """Stage a link (120000) or a submodule (160000) without making one on disk,
    which Windows allows only some accounts to do."""

    blob = subprocess.run(
        ["git", "-C", str(repo), "hash-object", "-w", "--stdin"],
        input=target.encode(),
        check=True,
        capture_output=True,
    ).stdout.decode().strip()
    git(repo, "update-index", "--add", "--cacheinfo", f"{mode},{blob},{path}")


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
