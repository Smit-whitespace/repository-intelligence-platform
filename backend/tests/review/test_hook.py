import os
import shutil
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path

import pytest
from app.review.git import GitError
from app.review.hook import HOOK_MARKER, hook_command, install_hook, uninstall_hook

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
    assert "from app.cli import main" in str(raised.value)
    assert "' review --staged" in str(raised.value)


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
    assert "-I -c '" in plain
    assert "' review --staged\n" in plain
    assert "--block" not in plain

    blocking = install_hook(
        repo, block=True, python=Path("/opt/py thon/python")
    ).read_text(encoding="utf-8")
    assert "' review --staged --block\n" in blocking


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


needs_sh = pytest.mark.skipif(shutil.which("sh") is None, reason="sh is not available")

NOTE = "rip: " + "accepted"
SELF_ACCEPTED_SKIP = (
    f'// {NOTE} RIP-T1 — flaky on Windows runner\nit.skip("works", () => {{}});\n'
)


def _fake_secret() -> str:
    return "TOKEN=" + "z" * 6 + "-not-a-real-" + "value\n"


def _hook_env(**extra: str) -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if k != "RIP_ACCEPT_REVIEWED"}
    env.pop("PYTHONPATH", None)
    env.update(extra)
    return env


def _run_hook(hook: Path, repo: Path, **extra: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["sh", str(hook)],
        cwd=repo,
        env=_hook_env(**extra),
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )


def _commit(repo: Path, **extra: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", "-c", "commit.gpgsign=false", "commit", "-q", "-m", "change"],
        cwd=repo,
        env=_hook_env(**extra),
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )


def _fake_interpreter(tmp_path: Path, status: int) -> Path:
    fake = tmp_path / "fake bin" / "python"
    fake.parent.mkdir(parents=True, exist_ok=True)
    fake.write_text(f"#!/bin/sh\nexit {status}\n", encoding="utf-8", newline="\n")
    fake.chmod(0o755)
    return fake


def test_hook_command_runs_isolated(repo: Path) -> None:
    text = install_hook(repo, block=True, python=Path("/x/python")).read_text(
        encoding="utf-8"
    )

    assert "\"/x/python\" -I -c 'import sys" in text
    assert "' review --staged --block" in text


def test_refusal_message_prints_isolated_command(repo: Path) -> None:
    hook = repo / ".git" / "hooks" / "pre-commit"
    hook.parent.mkdir(parents=True, exist_ok=True)
    hook.write_text("#!/bin/sh\n", encoding="utf-8")

    with pytest.raises(GitError) as raised:
        install_hook(repo, block=True, python=Path("/x/python"))

    assert str(raised.value).endswith(
        hook_command(block=True, python=Path("/x/python"))
    )


@needs_sh
@pytest.mark.parametrize(
    "shadow",
    [
        {"app/__init__.py": ""},
        {
            "app/__init__.py": "",
            "app/cli.py": "print('SHADOW-MARKER')\nraise SystemExit(0)\n",
        },
    ],
    ids=["app-package", "app-cli-module"],
)
def test_hook_ignores_repository_app_package(
    repo: Path, stage: Callable[[dict[str, str]], None], shadow: dict[str, str]
) -> None:
    for name, content in shadow.items():
        (repo / name).parent.mkdir(parents=True, exist_ok=True)
        (repo / name).write_text(content, encoding="utf-8")
    stage({"ok.py": "x = 1\n"})
    hook = install_hook(repo, block=False, python=Path(sys.executable))

    clean = _run_hook(hook, repo)

    assert clean.returncode == 0, clean.stderr
    assert "rip review --staged" in clean.stdout
    assert "SHADOW-MARKER" not in clean.stdout + clean.stderr

    stage({".env": _fake_secret()})
    blocked = _run_hook(hook, repo)

    assert blocked.returncode == 1
    assert "RIP-S3" in blocked.stdout
    assert "SHADOW-MARKER" not in blocked.stdout + blocked.stderr


@needs_sh
@pytest.mark.parametrize("block", [False, True])
@pytest.mark.parametrize("status", [2, 3, 127])
def test_hook_fails_open_when_rip_errors(
    repo: Path, tmp_path: Path, block: bool, status: int
) -> None:
    hook = install_hook(repo, block=block, python=_fake_interpreter(tmp_path, status))

    result = _run_hook(hook, repo)

    assert result.returncode == 0
    if status == 3:
        assert "RIP's check did not run" in result.stderr
        assert "(exit status 3)" in result.stderr
    else:
        assert f"RIP could not finish every check (exit status {status})" in result.stderr
        assert "did not run" not in result.stderr
    assert "--install-hook" in result.stderr
    assert "allowed to continue" in result.stderr


@needs_sh
@pytest.mark.parametrize("status", [0, 1])
def test_hook_passes_through_rip_verdict(repo: Path, tmp_path: Path, status: int) -> None:
    hook = install_hook(repo, block=True, python=_fake_interpreter(tmp_path, status))

    result = _run_hook(hook, repo)

    assert result.returncode == status
    assert "did not run" not in result.stderr


@needs_sh
def test_hook_fails_open_on_real_git_error(
    repo: Path, stage: Callable[[dict[str, str]], None], tmp_path: Path
) -> None:
    stage({".env": _fake_secret()})
    broken_index = tmp_path / "broken-index"
    broken_index.write_bytes(b"not an index")
    hook = install_hook(repo, block=True, python=Path(sys.executable))

    result = _run_hook(hook, repo, GIT_INDEX_FILE=str(broken_index))

    assert result.returncode == 0
    assert "RIP could not finish every check (exit status 2)" in result.stderr


@needs_sh
def test_git_commit_through_hook(
    repo: Path, stage: Callable[[dict[str, str]], None], tmp_path: Path
) -> None:
    # A broken RIP (exit 2) lets the commit through, in block mode too.
    install_hook(repo, block=True, python=_fake_interpreter(tmp_path, 2))
    stage({"a.py": "x = 1\n"})
    passed = _commit(repo)
    assert passed.returncode == 0, passed.stderr
    assert "RIP could not finish every check (exit status 2)" in passed.stderr

    # The real RIP blocks a staged secret file.
    install_hook(repo, block=True, python=Path(sys.executable))
    stage({".env": _fake_secret()})
    blocked = _commit(repo)
    assert blocked.returncode != 0
    assert "RIP-S3" in blocked.stdout + blocked.stderr
    head = subprocess.run(
        ["git", "log", "--format=%s"], cwd=repo, capture_output=True, text=True, check=True
    )
    assert head.stdout.splitlines() == ["change"]


@needs_sh
def test_git_commit_accept_reviewed_env_var(
    repo: Path, stage: Callable[[dict[str, str]], None]
) -> None:
    install_hook(repo, block=True, python=Path(sys.executable))
    stage({"web/a.test.js": SELF_ACCEPTED_SKIP})

    blocked = _commit(repo)
    assert blocked.returncode != 0
    assert "RIP_ACCEPT_REVIEWED" not in blocked.stdout + blocked.stderr

    accepted = _commit(repo, RIP_ACCEPT_REVIEWED="1")
    assert accepted.returncode == 0, accepted.stderr


def _python_without_rip(tmp_path: Path) -> Path:
    """A real interpreter that cannot import RIP's ``app`` package under ``-I``:
    the base interpreter behind this virtual environment."""

    base = Path(getattr(sys, "_base_executable", "") or sys.executable)
    probe = subprocess.run(
        [str(base), "-I", "-c", "import app.cli"],
        cwd=tmp_path,
        capture_output=True,
        check=False,
    )
    if probe.returncode == 0:
        pytest.skip("no interpreter without RIP's app package is available")
    return base


@needs_sh
@pytest.mark.parametrize("block", [False, True])
def test_hook_fails_open_when_package_cannot_be_imported(
    repo: Path, stage: Callable[[dict[str, str]], None], tmp_path: Path, block: bool
) -> None:
    hook = install_hook(repo, block=block, python=_python_without_rip(tmp_path))
    stage({"a.py": "x = 1\n"})

    result = _run_hook(hook, repo)

    assert result.returncode == 0
    assert "RIP's check did not run" in result.stderr
    assert "could not be imported (exit status 3)" in result.stderr
    assert "--install-hook" in result.stderr

    committed = _commit(repo)
    assert committed.returncode == 0, committed.stderr
    assert "could not be imported" in committed.stderr


@needs_sh
def test_launcher_exits_3_even_with_repository_app_cli(
    repo: Path, tmp_path: Path
) -> None:
    (repo / "app").mkdir()
    (repo / "app" / "__init__.py").write_text("", encoding="utf-8")
    (repo / "app" / "cli.py").write_text(
        "def main(argv):\n    print('SHADOW-MARKER')\n    return 0\n", encoding="utf-8"
    )
    hook = install_hook(repo, block=True, python=_python_without_rip(tmp_path))

    result = _run_hook(hook, repo)

    assert result.returncode == 0
    assert "SHADOW-MARKER" not in result.stdout + result.stderr
    assert "could not be imported" in result.stderr


def _python_with_a_crashing_check(tmp_path: Path) -> Path:
    """An ``sh`` wrapper around this interpreter: it takes the hook's own
    arguments and runs its launcher after replacing ``check_weakening``."""

    driver = tmp_path / "crashing.py"
    driver.write_text(
        "import sys\n"
        "from app.review import engine\n"
        "def crash(*args, **kwargs):\n"
        "    raise RuntimeError('boom')\n"
        "engine.check_weakening = crash\n"
        "launcher = sys.argv[3]\n"  # -I -c <launcher> review --staged
        "sys.argv = ['-c', *sys.argv[4:]]\n"
        "exec(launcher)\n",
        encoding="utf-8",
    )
    wrapper = tmp_path / "crashing bin" / "python"
    wrapper.parent.mkdir()
    wrapper.write_text(
        "#!/bin/sh\n"
        f'exec "{Path(sys.executable).as_posix()}" -I "{driver.as_posix()}" "$@"\n',
        encoding="utf-8",
        newline="\n",
    )
    wrapper.chmod(0o755)
    return wrapper


@needs_sh
@pytest.mark.parametrize("block", [False, True])
def test_commit_with_a_secret_file_is_refused_when_a_check_crashes(
    repo: Path, stage: Callable[[dict[str, str]], None], tmp_path: Path, block: bool
) -> None:
    install_hook(repo, block=block, python=_python_with_a_crashing_check(tmp_path))
    stage({"a.py": "x = 1\n"})
    passed = _commit(repo)
    assert passed.returncode == 0, passed.stderr  # it still fails open without one
    assert "RIP could not finish every check (exit status 2)" in passed.stderr
    assert "Did not run: weakened tests and errors (RuntimeError)" in passed.stdout + passed.stderr

    stage({".env": _fake_secret()})
    refused = _commit(repo)

    assert refused.returncode != 0
    assert "RIP-S3" in refused.stdout + refused.stderr
    head = subprocess.run(
        ["git", "log", "--format=%s"], cwd=repo, capture_output=True, text=True, check=True
    )
    assert head.stdout.splitlines() == ["change"]
