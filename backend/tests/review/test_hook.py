import shutil
import subprocess
from pathlib import Path

import pytest
from app.review.git import GitError
from app.review.hook import HOOK_MARKER, install_hook, uninstall_hook

from .conftest import git


def test_install_into_hooks_path(repo: Path) -> None:
    git(repo, "config", "core.hooksPath", ".husky")

    written = install_hook(repo, block=False, python=Path("/x/python"))

    assert written == repo / ".husky" / "pre-commit"
    assert HOOK_MARKER in written.read_text(encoding="utf-8")


def test_install_refuses_existing_hook(repo: Path) -> None:
    hook = repo / ".git" / "hooks" / "pre-commit"
    hook.parent.mkdir(parents=True, exist_ok=True)
    hook.write_text("#!/bin/sh\necho mine\n", encoding="utf-8")

    with pytest.raises(GitError) as raised:
        install_hook(repo, block=False, python=Path("/x/python"))

    assert hook.read_text(encoding="utf-8") == "#!/bin/sh\necho mine\n"
    assert "app.cli review --staged" in str(raised.value)


def test_install_replaces_own_hook(repo: Path) -> None:
    install_hook(repo, block=False, python=Path("/x/python"))
    written = install_hook(repo, block=True, python=Path("/x/python"))

    assert "--block" in written.read_text(encoding="utf-8")


def test_hook_script_contents(repo: Path) -> None:
    plain = install_hook(
        repo, block=False, python=Path("/opt/py thon/python")
    ).read_text(encoding="utf-8")
    assert plain.startswith("#!/bin/sh")
    assert HOOK_MARKER == "# installed by rip review"
    assert HOOK_MARKER in plain
    assert '"/opt/py thon/python"' in plain
    assert "-m app.cli review --staged" in plain
    assert "--block" not in plain

    blocking = install_hook(
        repo, block=True, python=Path("/opt/py thon/python")
    ).read_text(encoding="utf-8")
    assert "-m app.cli review --staged --block" in blocking


@pytest.mark.skipif(shutil.which("sh") is None, reason="sh is not available")
def test_hook_fails_open_when_interpreter_missing(repo: Path, tmp_path: Path) -> None:
    hook = install_hook(repo, block=True, python=tmp_path / "missing" / "python")

    result = subprocess.run(
        ["sh", str(hook)], cwd=repo, capture_output=True, text=True, check=False
    )

    assert result.returncode == 0
    assert "RIP's check did not run" in result.stderr
    assert "--install-hook" in result.stderr


def test_uninstall_removes_only_rip_hook(repo: Path) -> None:
    hook = install_hook(repo, block=False, python=Path("/x/python"))
    assert uninstall_hook(repo) is True
    assert not hook.exists()
    assert uninstall_hook(repo) is False

    hook.write_text("#!/bin/sh\necho mine\n", encoding="utf-8")
    assert uninstall_hook(repo) is False
    assert hook.exists()
