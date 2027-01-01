"""What a repository, or the user's git settings, could do to a review.

Everything here runs the real git on a real repository.
"""

import json
import os
import shutil
import stat
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path

import pytest

import app
from app.core.security.programs import find_program, windows_endings
from app.review import engine, impact, source_files
from app.review import git as review_git
from app.review.engine import review_staged
from app.review.git import list_staged, staged_change
from app.review.hook import install_hook
from app.review.impact import staged_impact
from app.review.report import ReviewReport, render_json, render_text
from tests.review.conftest import git

Stage = Callable[[dict[str, str]], None]

CANARY = "RIP_CANARY_" + "4ad1c7"
KEY = "AIza" + "a1B2" * 8 + "xY9"
NUMBERS = "".join(f"line number {n}\n" for n in range(60))

BACKEND = Path(app.__file__).resolve().parents[1]
"""Put first on the path of each child: RIP may be installed from another folder."""

windows_only = pytest.mark.skipif(os.name != "nt", reason="Windows looks there first")
posix_only = pytest.mark.skipif(os.name == "nt", reason="a script with no ending")
needs_sh = pytest.mark.skipif(shutil.which("sh") is None, reason="sh is not available")


def _review(repo: Path) -> ReviewReport:
    return review_staged(repo, block=False, accept_reviewed=False)


def _ids(report: ReviewReport) -> list[tuple[str, str]]:
    return [(item.finding.check_id, item.finding.path) for item in report.findings]


def _blob(repo: Path, content: bytes) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), "hash-object", "-w", "--stdin"],
        input=content, check=True, capture_output=True,
    ).stdout.decode().strip()  # fmt: skip


def _stage_entries(repo: Path, entries: dict[bytes, bytes]) -> None:
    """Stage files by the bytes of their paths, which need not be possible on disk."""

    lines = [f"100644 {_blob(repo, text)} 0\t".encode() + path for path, text in entries.items()]
    subprocess.run(
        ["git", "-C", str(repo), "update-index", "-z", "--index-info"],
        input=b"\0".join(lines) + b"\0", check=True, capture_output=True,
    )  # fmt: skip


# --- a program called git in the repository ------------------------------------------------


def _plant_git(folder: Path) -> None:
    """A harmless program under the name of git."""

    folder.mkdir(exist_ok=True)

    if os.name == "nt":
        shutil.copy(Path(os.environ["SYSTEMROOT"]) / "System32" / "hostname.exe", folder / "git.exe")
    else:
        (folder / "git").write_text("#!/bin/sh\necho planted\nexit 1\n", encoding="utf-8")
        (folder / "git").chmod(0o755)


def _user_environment(**extra: str) -> dict[str, str]:
    """Without the variable that some shells set and that hides the fault."""

    hidden = {"NODEFAULTCURRENTDIRECTORYINEXEPATH", "RIP_ACCEPT_REVIEWED", "PYTHONPATH"}
    return {k: v for k, v in os.environ.items() if k.upper() not in hidden} | extra


def _path_with(*folders: str) -> str:
    return os.pathsep.join([*folders, os.environ["PATH"]])


def _run_rip(repo: Path, **extra: str) -> subprocess.CompletedProcess[str]:
    code = (
        f"import sys; sys.path.insert(0, {str(BACKEND)!r}); "
        "from app.cli import main; sys.exit(main())"
    )
    return subprocess.run(
        [sys.executable, "-I", "-c", code, "review", "--staged"],
        cwd=repo, env=_user_environment(**extra), capture_output=True, encoding="utf-8",
        check=False,
    )  # fmt: skip


@windows_only
def test_a_git_in_the_repository_is_not_run(repo: Path, stage: Stage) -> None:
    stage({".env": "A=1\n"})
    _plant_git(repo)

    done = _run_rip(repo)

    assert "RIP-S3" in done.stdout, done.stderr
    assert done.returncode == 1


@pytest.mark.parametrize("entries", [(".",), ("",), ("tools",), ("./tools", ".")])
def test_a_git_in_a_relative_folder_on_path_is_not_run(
    repo: Path, stage: Stage, entries: tuple[str, ...]
) -> None:
    stage({".env": "A=1\n"})
    _plant_git(repo)
    _plant_git(repo / "tools")

    done = _run_rip(repo, PATH=_path_with(*entries))

    assert "RIP-S3" in done.stdout, done.stderr
    assert done.returncode == 1


def test_the_current_folder_written_in_full_on_path_is_left_out(
    repo: Path, stage: Stage
) -> None:
    stage({".env": "A=1\n"})
    _plant_git(repo)

    assert _run_rip(repo, PATH=_path_with(str(repo))).returncode == 1


def _python_for_the_hook(tmp_path: Path) -> Path:
    """An ``sh`` wrapper that takes the hook's arguments and runs its launcher."""

    driver = tmp_path / "driver.py"
    driver.write_text(
        f"import sys\nsys.path.insert(0, {str(BACKEND)!r})\n"
        "launcher = sys.argv[3]\n"  # -I -c <launcher> review --staged
        "sys.argv = ['-c', *sys.argv[4:]]\n"
        "exec(launcher)\n",
        encoding="utf-8",
    )
    wrapper = tmp_path / "python"
    wrapper.write_text(
        "#!/bin/sh\n"
        f'exec "{Path(sys.executable).as_posix()}" -I "{driver.as_posix()}" "$@"\n',
        encoding="utf-8",
        newline="\n",
    )
    wrapper.chmod(0o755)
    return wrapper


@needs_sh
@windows_only
@pytest.mark.parametrize("path", [None, "."])
def test_a_commit_through_the_hook_runs_no_git_of_the_repository(
    repo: Path, stage: Stage, tmp_path: Path, path: str | None
) -> None:
    install_hook(repo, block=False, python=_python_for_the_hook(tmp_path))
    stage({".env": "A=1\n"})
    _plant_git(repo)
    extra = {} if path is None else {"PATH": _path_with(path)}

    done = subprocess.run(
        [str(shutil.which("git")), "-c", "commit.gpgsign=false", "commit", "-q", "-m", "x"],
        cwd=repo, env=_user_environment(**extra), capture_output=True, encoding="utf-8",
        check=False,
    )  # fmt: skip

    assert done.returncode != 0
    assert "RIP-S3" in done.stdout + done.stderr


def test_git_gets_the_same_rules_for_what_it_starts(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PATH", _path_with(".", "", "tools"))

    given = review_git._environment()

    assert given["NODEFAULTCURRENTDIRECTORYINEXEPATH"] == "1"
    assert all(os.path.isabs(folder) for folder in given["PATH"].split(os.pathsep))
    assert len({name.upper() for name in given}) == len(given)


def test_without_git_on_path_the_message_is_the_same(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("PATH", str(tmp_path))

    with pytest.raises(review_git.GitError, match="^git was not found on PATH$"):
        review_git.run_git(tmp_path, ["status"])
    with pytest.raises(review_git.GitError, match="^git was not found on PATH$"):
        review_git.start_git(tmp_path, ["cat-file", "--batch"])


@windows_only
def test_a_git_cmd_is_passed_over_for_the_real_git(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "git.cmd").write_text("@echo shim\n", encoding="utf-8")
    monkeypatch.setenv("PATH", _path_with(str(tmp_path)))

    assert review_git._git_program().lower().endswith("git.exe")


@windows_only
def test_programs_are_found_by_the_endings_of_windows(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for name in ("tool", "tool.cmd"):
        (tmp_path / name).write_text("", encoding="utf-8")
    monkeypatch.setenv("PATH", f'"{tmp_path}"')
    monkeypatch.setenv("PATHEXT", ".EXE;.CMD")

    found = find_program("tool", windows_endings("tool"))

    assert found is not None and found.lower() == str(tmp_path / "tool.cmd").lower()
    assert find_program("tool.cmd", windows_endings("tool.cmd")) == str(tmp_path / "tool.cmd")


@posix_only
def test_a_file_that_may_not_be_run_is_passed_over(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "git").write_text("", encoding="utf-8")
    (tmp_path / "git").chmod(stat.S_IRUSR)
    monkeypatch.setenv("PATH", _path_with(str(tmp_path)))

    assert find_program("git") not in (None, str(tmp_path / "git"))


# --- the user's git settings ---------------------------------------------------------------


@pytest.mark.parametrize("limit", ["1", "1000"])
def test_a_low_rename_limit_hides_no_secret_file(repo: Path, stage: Stage, limit: str) -> None:
    stage({".env": f"{CANARY}\n{NUMBERS}", "b.txt": NUMBERS.replace("line", "row")})
    git(repo, "commit", "-qm", "old")
    git(repo, "config", "diff.renameLimit", limit)
    git(repo, "rm", "-q", "--cached", ".env", "b.txt")
    stage(
        {
            "notes.txt": f"{CANARY}\n{NUMBERS}more\n",
            "c.txt": NUMBERS.replace("line", "row") + "more\n",
        }
    )

    staged = list_staged(repo)
    text, _ = staged_change(repo, staged)

    assert ("RIP-S3", "notes.txt") in _ids(_review(repo))
    assert CANARY not in text
    assert "rename from b.txt" in text


def test_the_files_of_a_submodule_are_not_shown(repo: Path, tmp_path: Path, stage: Stage) -> None:
    inner = repo / "inner"
    inner.mkdir()
    git(inner, "init", "-q")
    git(inner, "config", "user.name", "Test")
    git(inner, "config", "user.email", "test@example.com")
    for number in (1, 2):
        (inner / ".env").write_text(f"{CANARY}={number}\n", encoding="utf-8")
        git(inner, "add", ".env")
        git(inner, "commit", "-qm", str(number))
    git(inner, "checkout", "-q", "HEAD~1")
    git(repo, "add", "inner")
    git(repo, "commit", "-qm", "old")
    git(inner, "checkout", "-q", "-")
    git(repo, "add", "inner")
    git(repo, "config", "diff.submodule", "diff")

    text, _ = staged_change(repo, list_staged(repo))
    report = _review(repo)

    assert CANARY not in text
    assert report.checked_files == 0
    assert sum(report.not_read.values()) == 1


# --- a clone without all the files ---------------------------------------------------------


@pytest.fixture
def partial(repo: Path, stage: Stage, tmp_path: Path) -> Path:
    """A clone that has the content of ``top.py`` only."""

    stage(
        {
            "top.py": "from lib.names import gone\n",
            "lib/__init__.py": "",
            "lib/names.py": "def gone():\n    pass\n",
            "lib/user.py": "from top import old\n",
            "lib/big.py": NUMBERS,
            "lib/.env": f"A=1\n{NUMBERS}",
            ".env.example": "API_KEY=s3cr3t-Pa55\n",
            "old/.env": f"{CANARY}\n{NUMBERS}",
        }
    )
    git(repo, "commit", "-qm", "old")
    git(repo, "config", "uploadpack.allowFilter", "true")
    clone = tmp_path / "clone"
    url = repo.resolve().as_uri()
    git(repo, "clone", "-q", "--no-checkout", "--filter=blob:none", url, str(clone))
    git(clone, "config", "user.name", "Test")
    git(clone, "config", "user.email", "test@example.com")
    # Otherwise "git add" reads the staged version, and so downloads it.
    git(clone, "config", "core.autocrlf", "false")
    git(clone, "sparse-checkout", "set", "--no-cone", "/top.py")
    git(clone, "checkout", "-q")
    return clone


def _missing(clone: Path) -> int:
    done = subprocess.run(
        ["git", "-C", str(clone), "rev-list", "--objects", "--all", "--missing=print"],
        check=True, capture_output=True,
    )  # fmt: skip
    return sum(line.startswith(b"?") for line in done.stdout.splitlines())


def _stage_in(clone: Path, files: dict[str, str]) -> None:
    for name, text in files.items():
        (clone / name).parent.mkdir(parents=True, exist_ok=True)
        (clone / name).write_text(text, encoding="utf-8")
        git(clone, "add", "--sparse", name)


def test_a_partial_clone_downloads_nothing_and_says_what_it_lacks(partial: Path) -> None:
    _stage_in(
        partial,
        {"lib/names.py": "x = 1\n", "top.py": "y = 1\n", "tests/test_a.py": f'k = "{KEY}"\n'},
    )
    before = _missing(partial)

    report = _review(partial)
    text = render_text(report)

    assert before > 0 and _missing(partial) == before
    assert ("RIP-S1", "tests/test_a.py") in _ids(report)
    assert report.not_run == ()
    assert report.not_in_clone == ("lib/names.py",)
    assert report.not_read == {".py": 1}
    assert "not in this clone, or part of" in text
    assert "does not have the file, now or as it was before:\n  lib/names.py\n" in text
    assert [item.path for item in report.examples_not_read] == [".env.example"]
    assert "  .env.example  not in this clone" in text
    assert "lib/names.py" in {item.path for item in report.names_not_compared}
    data = json.loads(render_json(report))
    assert data["not_in_clone"] == ["lib/names.py"]
    assert data["examples_not_read"] == [{"path": ".env.example", "what": "not in this clone"}]


def test_files_git_could_not_search_for_a_removed_name_are_named(partial: Path) -> None:
    (partial / "top.py").write_text("old = 1\n", encoding="utf-8")
    git(partial, "add", "top.py")
    git(partial, "commit", "-qm", "define", "--no-verify")
    _stage_in(partial, {"top.py": "new = 1\n"})

    report = _review(partial)

    assert report.not_run == ()
    assert {"lib/user.py", "lib/big.py"} <= {item.path for item in report.names_not_compared}


def test_a_missing_file_hides_no_other_rename_from_a_secret(partial: Path) -> None:
    _stage_in(partial, {"here/.env": f"{CANARY}\n{NUMBERS}"})
    git(partial, "commit", "-qm", "a secret that is here", "--no-verify")
    git(partial, "rm", "-q", "--cached", "--sparse", "here/.env", "lib/.env", "lib/big.py")
    _stage_in(partial, {"notes.txt": f"{CANARY}\n{NUMBERS}more\n", "a.env.txt": f"k = '{KEY}'\n"})

    report = _review(partial)

    assert _ids(report) == [("RIP-S3", "notes.txt"), ("RIP-S4", "a.env.txt")]
    assert report.not_in_clone == ("lib/.env", "lib/big.py")
    assert report.not_read == {".py": 1}


def test_the_impact_list_works_in_a_partial_clone(partial: Path) -> None:
    _stage_in(partial, {"lib/names.py": "x = 1\n", "top.py": "y = 1\n"})

    impact = staged_impact(partial)

    assert impact.not_compared == ("lib/names.py",)
    assert "lib/big.py" in impact.not_read


def test_an_ordinary_failure_is_not_called_a_missing_file(
    repo: Path, stage: Stage, monkeypatch: pytest.MonkeyPatch
) -> None:
    stage({"a.py": "x = 1\n"})

    def failing(*args: object, **kwargs: object) -> str:
        raise review_git.GitError("no")

    monkeypatch.setattr(review_git, "staged_diff", failing)

    report = _review(repo)

    assert [item.check for item in report.not_run] == ["reading the change"]
    assert report.not_in_clone == ()


# --- paths that are not UTF-8 --------------------------------------------------------------

ODD = b"caf\xe9"


@pytest.mark.parametrize("in_batches", [False, True])
def test_a_secret_file_below_a_path_that_is_not_utf8_is_not_read(
    repo: Path, monkeypatch: pytest.MonkeyPatch, in_batches: bool
) -> None:
    _stage_entries(
        repo,
        {
            ODD + b"/.env": CANARY.encode(),
            ODD + b"[1]/.env": CANARY.encode(),
            ODD + b".py": f'key = "{KEY}"  # \xe9\n'.encode("latin-1"),
            b"cafe.py": b"x = 1\n",
        },
    )
    if in_batches:
        monkeypatch.setattr(review_git, "MAX_PATHSPEC_CHARACTERS", 30)

    staged = list_staged(repo)
    text, _ = staged_change(repo, staged)
    report = _review(repo)

    assert CANARY not in text
    assert "caf\udce9/.env" in [item.path for item in staged]
    assert sorted(item.finding.check_id for item in report.findings) == [
        "RIP-S3", "RIP-S3", "RIP-S4",
    ]  # fmt: skip
    assert report.checked_files == 2
    for shown in (render_text(report), render_json(report)):
        shown.encode("utf-8")
        assert "caf\N{REPLACEMENT CHARACTER}/.env" in shown


def test_odd_paths_go_through_every_check(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _stage_entries(
        repo,
        {
            b"app/__init__.py": b"",
            b"app/names.py": b"def gone():\n    pass\n",
            b"app/" + ODD + b".py": b"from app.names import gone\n",
            ODD + b"/id_rsa.py": b"from app.names import gone\n",
        },
    )
    git(repo, "commit", "-qm", "old")
    _stage_entries(repo, {b"app/names.py": b"x = 1\n", b"a." + ODD: b"text\n"})

    report = _review(repo)
    text = render_text(report) + render_json(report)

    assert ("RIP-G1", "app/caf\udce9.py") in _ids(report)
    assert report.not_checked == {".caf\N{REPLACEMENT CHARACTER}": 1}
    assert [item.path for item in report.names_not_compared] == ["caf\udce9/id_rsa.py"]
    assert report.not_run == ()
    text.encode("utf-8")
    staged_impact(repo)


def test_the_command_prints_an_odd_path(repo: Path) -> None:
    _stage_entries(repo, {ODD + b"/.env": b"A=1\n"})

    done = _run_rip(repo)

    assert done.returncode == 1
    assert "caf\N{REPLACEMENT CHARACTER}/.env" in done.stdout


# --- a large change ------------------------------------------------------------------------


def test_a_large_change_beside_a_secret_file_is_not_read_whole(
    repo: Path, stage: Stage, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(engine, "MAX_BESIDE_SECRET", 500)
    stage({"a.py": "x = 1\n", "big.txt": NUMBERS})

    assert _review(repo).not_run == ()  # without a secret file nothing is at stake

    stage({".env": "A=1\n"})
    report = _review(repo)

    assert _ids(report) == [("RIP-S3", ".env")]
    assert report.exit_code == 1
    assert [item.check for item in report.not_run] == ["reading the change"]
    assert "a staged secret file already blocks" in render_text(report)


def test_the_limit_counts_all_commands_of_one_change(
    repo: Path, stage: Stage, monkeypatch: pytest.MonkeyPatch
) -> None:
    stage({".env": "A=1\n", "a.txt": NUMBERS, "b.txt": NUMBERS.upper()})
    whole, _ = staged_change(repo, list_staged(repo))
    monkeypatch.setattr(review_git, "MAX_PATHSPEC_CHARACTERS", 10)

    assert staged_change(repo, list_staged(repo), at_most=len(whole))[0] == whole
    with pytest.raises(review_git.OutputTooLong):
        staged_change(repo, list_staged(repo), at_most=len(whole) - 1)


# --- what is counted, and read -------------------------------------------------------------


def test_a_file_renamed_from_a_secret_one_is_not_counted_as_checked(
    repo: Path, stage: Stage
) -> None:
    stage({".env": NUMBERS})
    git(repo, "commit", "-qm", "old")
    git(repo, "mv", ".env", "settings.txt")

    report = _review(repo)

    assert _ids(report) == [("RIP-S3", "settings.txt")]
    assert report.not_checked == {} and report.checked_files == 0


def test_example_files_cost_no_git_process_of_their_own(
    repo: Path, stage: Stage, monkeypatch: pytest.MonkeyPatch
) -> None:
    stage({f"{n}/.env.example": f"API_KEY=s3cr3t-Pa55-{n}\n" for n in range(5)})
    git(repo, "commit", "-qm", "old")
    started: list[str] = []
    real = subprocess.Popen.__init__

    def counting(self: object, args: list[str], *rest: object, **options: object) -> None:
        started.append(" ".join(args))
        real(self, args, *rest, **options)  # type: ignore[arg-type]

    stage({"a.py": "x = 1\n"})
    monkeypatch.setattr(subprocess.Popen, "__init__", counting)
    _review(repo)
    assert len(started) == 4
    assert not any("cat-file" in command for command in started)

    stage({"tests/test_a.py": 'login("s3cr3t-Pa55-3")\n'})
    started.clear()
    report = _review(repo)
    assert _ids(report) == [("RIP-S1", "tests/test_a.py")]
    assert len(started) == 5


def test_an_ending_in_capitals_is_a_source_file_for_every_check(
    repo: Path, stage: Stage
) -> None:
    stage({"app/names.PY": "def gone():\n    pass\n", "app/user.py": "from .names import gone\n"})
    git(repo, "commit", "-qm", "old")
    _stage_entries(repo, {b"app/names.PY": b"x = (\n"})

    report = _review(repo)

    assert source_files.is_source is impact.is_source
    assert [item.path for item in report.names_not_compared] == ["app/names.PY"]
    assert staged_impact(repo).not_compared == ("app/names.PY",)
