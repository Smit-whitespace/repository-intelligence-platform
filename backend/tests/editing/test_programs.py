"""The program of a validation command is not taken from RIP's current folder."""

import os
import shutil
import sys
from pathlib import Path

import pytest

from app.editing.validation import ValidationCommand, ValidationConfig, ValidationRunner


def _run(root: Path, program: str) -> tuple[bool, str]:
    config = ValidationConfig(
        commands=[ValidationCommand(name="check", argv=[program, "--version"])]
    )
    [result] = ValidationRunner().run(root, config).results
    return result.passed, result.output


def _plant(folder: Path, name: str) -> None:
    """A harmless program that would pass, under the name of another one."""

    if os.name == "nt":
        shutil.copy(Path(os.environ["SYSTEMROOT"]) / "System32" / "where.exe", folder / f"{name}.exe")
    else:
        (folder / name).write_text("#!/bin/sh\necho planted\n", encoding="utf-8")
        (folder / name).chmod(0o755)


@pytest.mark.parametrize("path", ["", "."])
def test_a_program_in_the_current_folder_is_not_run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, path: str
) -> None:
    _plant(tmp_path, "rip-planted")
    monkeypatch.delenv("NoDefaultCurrentDirectoryInExePath", raising=False)
    monkeypatch.setenv("PATH", path + os.pathsep + os.environ["PATH"])
    monkeypatch.chdir(tmp_path)

    passed, output = _run(tmp_path, "rip-planted")

    assert not passed
    assert output == "Could not start 'rip-planted': it was not found on PATH"


def test_programs_on_path_and_by_their_full_path_still_start(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(
        "PATH", str(Path(sys.executable).parent) + os.pathsep + os.environ["PATH"]
    )

    for program in ("python", sys.executable):
        passed, output = _run(tmp_path, program)
        assert passed, output
        assert "Python" in output
