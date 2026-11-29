import os
import subprocess
import sys
from pathlib import Path

import pytest

from app.cli import main


BACKEND = Path(__file__).resolve().parents[2]


def run_cli(
    cwd: Path, *args: str, env: dict[str, str] | None = None
) -> subprocess.CompletedProcess[bytes]:
    base = {**os.environ, "PYTHONPATH": str(BACKEND), **(env or {})}
    if env is None or "RIP_ACCEPT_REVIEWED" not in env:
        base.pop("RIP_ACCEPT_REVIEWED", None)
    env = base
    env.pop("PYTHONIOENCODING", None)
    env.pop("PYTHONUTF8", None)
    return subprocess.run(
        [sys.executable, "-m", "app.cli", *args],
        cwd=cwd,
        env=env,
        capture_output=True,
        check=False,
    )


def test_cli_imports_only_review() -> None:
    code = (
        "import app.cli, sys; "
        "print(any(m.startswith(('chromadb','fastapi','ollama')) for m in sys.modules))"
    )
    result = subprocess.run(
        [sys.executable, "-c", code],
        cwd=BACKEND,
        capture_output=True,
        text=True,
        check=True,
    )
    assert result.stdout.strip() == "False"


def test_cli_from_subdirectory(repo: Path, stage) -> None:  # type: ignore[no-untyped-def]
    stage({"sub/.env": "TOKEN=abcdefghijklmnopqrstuvwxyz\n"})

    result = run_cli(repo / "sub", "review", "--staged")

    out = result.stdout.decode("utf-8")
    assert "sub/.env" in out
    assert "../" not in out


def test_cli_exit_codes(repo: Path, stage, tmp_path: Path) -> None:  # type: ignore[no-untyped-def]
    stage({"a.py": "x = 1\n"})
    assert run_cli(repo, "review", "--staged").returncode == 0

    stage({".env": "TOKEN=abcdefghijklmnopqrstuvwxyz\n"})
    blocked = run_cli(repo, "review", "--staged")
    assert blocked.returncode == 1
    assert b"abcdefghijklmnopqrstuvwxyz" not in blocked.stdout

    outside = tmp_path / "outside"
    outside.mkdir()
    failed = run_cli(outside, "review", "--staged")
    assert failed.returncode == 2
    assert "not a git repository" in failed.stderr.decode("utf-8")


def test_cli_output_is_utf8_without_io_encoding(repo: Path, stage) -> None:  # type: ignore[no-untyped-def]
    stage({"a.py": "x = 1\n"})

    # The "Not checked" line names unsupported languages with a dash.
    stage({"main.go": "package main\n"})
    result = run_cli(repo, "review", "--staged")
    assert "—" in result.stdout.decode("utf-8")


def test_help_documents_acceptance_notes(capsys) -> None:  # type: ignore[no-untyped-def]
    with pytest.raises(SystemExit) as stop:
        main(["review", "--help"])

    assert stop.value.code == 0
    help_text = capsys.readouterr().out
    assert "rip: accepted RIP-XN" in help_text
    assert "three words" in help_text


def test_main_returns_exit_code(repo: Path, stage, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    stage({"a.py": "x = 1\n"})
    monkeypatch.chdir(repo)

    assert main(["review", "--staged"]) == 0


def test_main_requires_an_action(repo: Path, monkeypatch, capsys) -> None:  # type: ignore[no-untyped-def]
    monkeypatch.chdir(repo)

    with pytest.raises(SystemExit) as stop:
        main(["review"])

    assert stop.value.code == 2


NOTE = "rip: " + "accepted"
SELF_ACCEPTED_SKIP = (
    f'// {NOTE} RIP-T1 — flaky on Windows runner\nit.skip("works", () => {{}});\n'
)


def test_main_uncaught_exception_returns_2(
    repo: Path, stage, monkeypatch, capsys  # type: ignore[no-untyped-def]
) -> None:
    from app.review import engine

    stage({"a.py": "x = 1\n"})
    monkeypatch.chdir(repo)
    leaked = "content-" + "that-must-not-print"

    def explode(*args: object, **kwargs: object) -> None:
        raise IndexError(leaked)

    monkeypatch.setattr(engine, "review_staged", explode)

    assert main(["review", "--staged", "--block"]) == 2
    err = capsys.readouterr().err
    assert "IndexError" in err
    assert "did not run" in err
    assert leaked not in err
    assert err.count("\n") == 1


def test_main_import_failure_returns_2(repo: Path, monkeypatch, capsys) -> None:  # type: ignore[no-untyped-def]
    monkeypatch.chdir(repo)
    monkeypatch.setitem(sys.modules, "app.review.engine", None)

    assert main(["review", "--staged"]) == 2
    assert "ModuleNotFoundError" in capsys.readouterr().err


def test_git_error_message_is_escaped(repo: Path, monkeypatch, capsys) -> None:  # type: ignore[no-untyped-def]
    from app.review import engine
    from app.review.git import GitError

    monkeypatch.chdir(repo)

    def fail(*args: object, **kwargs: object) -> None:
        raise GitError("bad\x1b[2Kpath")

    monkeypatch.setattr(engine, "review_staged", fail)

    assert main(["review", "--staged"]) == 2
    err = capsys.readouterr().err
    assert "\x1b" not in err
    assert "bad\\x1b[2Kpath" in err


def test_accept_reviewed_env_var(repo: Path, stage) -> None:  # type: ignore[no-untyped-def]
    stage({"web/a.test.js": SELF_ACCEPTED_SKIP})

    blocked = run_cli(repo, "review", "--staged", "--block")
    assert blocked.returncode == 1

    accepted = run_cli(
        repo, "review", "--staged", "--block", env={"RIP_ACCEPT_REVIEWED": "1"}
    )
    assert accepted.returncode == 0
    assert b"Self-accepted in this commit" in accepted.stdout
    assert b"RIP_ACCEPT_REVIEWED" not in accepted.stdout
    assert b"RIP_ACCEPT_REVIEWED" not in blocked.stdout
    assert NOTE.encode() not in accepted.stdout + blocked.stdout

    for other in ("true", "0", "yes", ""):
        result = run_cli(
            repo, "review", "--staged", "--block", env={"RIP_ACCEPT_REVIEWED": other}
        )
        assert result.returncode == 1, other


def test_accept_reviewed_env_var_never_accepts_secret_file(repo: Path, stage) -> None:  # type: ignore[no-untyped-def]
    stage({".env": "TOKEN=" + "q" * 8 + "-not-real\n"})

    result = run_cli(repo, "review", "--staged", env={"RIP_ACCEPT_REVIEWED": "1"})

    assert result.returncode == 1


def test_help_documents_env_override(capsys) -> None:  # type: ignore[no-untyped-def]
    with pytest.raises(SystemExit) as stop:
        main(["review", "--help"])

    assert stop.value.code == 0
    help_text = capsys.readouterr().out
    assert "RIP_ACCEPT_REVIEWED=1" in help_text
    assert "agent can set it too" in help_text
