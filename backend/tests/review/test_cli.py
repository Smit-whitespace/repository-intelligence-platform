import os
import subprocess
import sys
from pathlib import Path

from app.cli import main


BACKEND = Path(__file__).resolve().parents[2]


def run_cli(cwd: Path, *args: str) -> subprocess.CompletedProcess[bytes]:
    env = {**os.environ, "PYTHONPATH": str(BACKEND)}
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
    try:
        main(["review", "--help"])
    except SystemExit as stop:
        assert stop.code == 0

    help_text = capsys.readouterr().out
    assert "rip: accepted RIP-XN" in help_text
    assert "three words" in help_text


def test_main_returns_exit_code(repo: Path, stage, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    stage({"a.py": "x = 1\n"})
    monkeypatch.chdir(repo)

    assert main(["review", "--staged"]) == 0


def test_main_requires_an_action(repo: Path, monkeypatch, capsys) -> None:  # type: ignore[no-untyped-def]
    monkeypatch.chdir(repo)

    try:
        main(["review"])
    except SystemExit as stop:
        assert stop.code == 2
