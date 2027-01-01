import subprocess
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from app.review import engine
from app.review import git as review_git
from app.review.diff import DiffLine, FileDiff, Hunk
from app.review.engine import review_parsed, review_staged
from app.review.git import StagedPath
from app.review.report import NotRun, ReviewReport, render_json, render_text

from .conftest import git

SECRET = "s3cr3t-Pa55-" + "real"
EXAMPLE = f"# API_KEY={SECRET}\nPORT=8000\n"
TEST_FILE = f'def test_cfg():\n    assert load() == "{SECRET}"\n'
NOTE = "rip: " + "accepted"
DASH = "—"
SKIP_WITH_NOTE = f'// {NOTE} RIP-T1 {DASH} flaky on Windows runner\nit.skip("works", () => {{}});\n'


def _ids(report: ReviewReport) -> list[str]:
    return [r.finding.check_id for r in report.findings]


def _review(repo: Path, *, block: bool = False, accept: bool = False) -> ReviewReport:
    return review_staged(repo, block=block, accept_reviewed=accept)


def test_owner_story_one_commit(repo: Path, stage: Callable) -> None:
    stage({".env.example": EXAMPLE, "tests/test_cfg.py": TEST_FILE})

    report = _review(repo)

    assert "RIP-S2" in _ids(report)
    assert "RIP-S1" in _ids(report)


def test_owner_story_two_commits(repo: Path, stage: Callable) -> None:
    stage({".env.example": EXAMPLE})
    git(repo, "commit", "-q", "-m", "example")
    stage({"tests/test_cfg.py": TEST_FILE})

    assert _ids(_review(repo)) == ["RIP-S1"]


def test_port_is_not_an_example_secret(repo: Path, stage: Callable) -> None:
    stage({".env.example": EXAMPLE})
    git(repo, "commit", "-q", "-m", "example")
    stage({"tests/test_cfg.py": 'def test_p():\n    assert port() == "8000"\n'})

    assert _review(repo).findings == ()


def test_note_accepts_and_is_still_reported(repo: Path, stage: Callable) -> None:
    stage({"web/a.test.js": SKIP_WITH_NOTE})

    report = _review(repo)

    [item] = report.findings
    assert item.finding.check_id == "RIP-T1"
    assert item.accepted and item.self_accepted
    assert item.reason == "flaky on Windows runner"
    assert report.notes == 1


def test_self_accepted_blocks_in_block_mode(repo: Path, stage: Callable) -> None:
    stage({"web/a.test.js": SKIP_WITH_NOTE})

    assert _review(repo, block=True).exit_code == 1
    assert _review(repo, block=True, accept=True).exit_code == 0


def test_warn_mode_open_finding_does_not_block(repo: Path, stage: Callable) -> None:
    stage({"web/a.test.js": 'it.skip("works", () => {});\n'})

    assert _review(repo).exit_code == 0
    assert _review(repo, block=True).exit_code == 1


def test_note_on_same_line_accepts(repo: Path, stage: Callable) -> None:
    stage({"web/a.test.js": f'it.skip("w", f); // {NOTE} RIP-T1 {DASH} known flaky runner\n'})

    [item] = _review(repo).findings
    assert item.accepted


def test_note_two_lines_above_does_not_accept(repo: Path, stage: Callable) -> None:
    stage(
        {
            "web/a.test.js": f"// {NOTE} RIP-T1 {DASH} known flaky runner\n"
            "const a = 1;\n"
            'it.skip("w", f);\n'
        }
    )

    report = _review(repo)

    t1 = next(r for r in report.findings if r.finding.check_id == "RIP-T1")
    assert not t1.accepted
    assert "RIP-NOTE" in _ids(report)


def test_invalid_note_accepts_nothing(repo: Path, stage: Callable) -> None:
    stage(
        {
            "web/a.test.js": f'// {NOTE} RIP-T1\nit.skip("w", f);\n',
            "web/b.test.js": f'// {NOTE} RIP-Z9 {DASH} some good reason\nit.skip("w", f);\n',
        }
    )

    report = _review(repo)

    assert _ids(report).count("RIP-NOTE") == 2
    t1 = [r for r in report.findings if r.finding.check_id == "RIP-T1"]
    assert len(t1) == 2 and not any(r.accepted for r in t1)
    note = next(r for r in report.findings if r.finding.check_id == "RIP-NOTE")
    assert note.finding.informational and not note.blocks
    assert NOTE not in note.finding.message
    assert report.notes == 0


def test_t2_accepts_note_anywhere_in_hunk(repo: Path, stage: Callable) -> None:
    stage({"tests/test_a.py": "def test_a():\n    assert f() == 1\n    assert g() == 2\n"})
    git(repo, "commit", "-q", "-m", "t")
    stage(
        {
            "tests/test_a.py": "def test_a():\n    f()\n    g()\n"
            f"    # {NOTE} RIP-T2 {DASH} moved to another suite\n"
        }
    )

    [item] = _review(repo).findings
    assert item.finding.check_id == "RIP-T2"
    assert item.accepted and item.self_accepted


def test_s3_blocks_in_warn_mode_and_cannot_be_accepted(repo: Path, stage: Callable) -> None:
    stage({".env": "TOKEN=" + SECRET + "\n"})

    for accept in (False, True):
        report = _review(repo, accept=accept)
        assert report.exit_code == 1
        [item] = report.findings
        assert item.finding.check_id == "RIP-S3" and item.blocks and not item.accepted


def test_secret_file_content_is_never_read(repo: Path, stage: Callable) -> None:
    stage({".env": "TOKEN=" + SECRET + "\n", "a.py": "x = 1\n"})

    report = _review(repo)

    assert report.changed_lines == 1
    assert report.checked_files == 1


def test_t4_never_blocks(repo: Path, stage: Callable) -> None:
    stage({"tests/test_a.py": "def test_a():\n    assert f() == 42\n", "src/a.py": "x = 1\n"})
    git(repo, "commit", "-q", "-m", "t")
    stage({"tests/test_a.py": "def test_a():\n    assert f() == 41\n", "src/a.py": "x = 2\n"})

    report = _review(repo, block=True)

    assert _ids(report) == ["RIP-T4"]
    assert report.exit_code == 0


def test_not_checked_counts(repo: Path, stage: Callable) -> None:
    stage({"main.go": "package main\n", "lib.rs": "fn main() {}\n", "a.py": "x = 1\n"})

    report = _review(repo)

    assert report.not_checked == {".go": 1, ".rs": 1}
    assert report.checked_files == 1


def test_review_parsed_is_pure_and_names_extensionless_files() -> None:
    files = [
        FileDiff("blob", None, (), True, False, False),
        FileDiff("sub", None, (), False, True, False),
    ]
    staged = [StagedPath("blob", "A", None), StagedPath("sub", "A", None)]

    report = review_parsed(files, staged, {}, block=False, accept_reviewed=False, seconds=0.5)

    assert report.not_checked == {"(binary)": 1, "(no extension)": 1}
    assert report.seconds == 0.5
    assert report.blocking_requested is False


def test_changed_lines_counts_added_and_removed() -> None:
    hunk = Hunk(
        (
            DiffLine("removed", 1, "a"),
            DiffLine("added", 1, "b"),
            DiffLine("context", 2, "c"),
        )
    )
    files = [FileDiff("a.py", None, (hunk,), False, False, False)]

    report = review_parsed(
        files, [StagedPath("a.py", "M", None)], {}, block=False, accept_reviewed=False
    )

    assert report.changed_lines == 2


def test_mismatched_note_id_accepts_nothing(repo: Path, stage: Callable) -> None:
    stage({"web/a.test.js": f'// {NOTE} RIP-T4 {DASH} known flaky runner\nit.skip("w", f);\n'})

    report = _review(repo, block=True)

    t1 = next(r for r in report.findings if r.finding.check_id == "RIP-T1")
    assert not t1.accepted and t1.blocks
    assert report.exit_code == 1
    stray = next(r for r in report.findings if r.finding.check_id == "RIP-NOTE")
    assert "RIP-T4" in stray.finding.message and not stray.blocks


def test_matching_note_id_accepts(repo: Path, stage: Callable) -> None:
    stage({"web/a.test.js": f'// {NOTE} RIP-T1 {DASH} known flaky runner\nit.skip("w", f);\n'})

    report = _review(repo)

    assert _ids(report) == ["RIP-T1"]
    assert report.findings[0].accepted


def test_one_note_accepts_only_its_own_finding(repo: Path, stage: Callable) -> None:
    body = f"// {NOTE} RIP-T1 {DASH} known flaky runner\n" 'it.skip("w", f); // @ts-ignore\n'
    stage({"web/a.test.js": body})

    report = _review(repo, block=True)

    by_id = {r.finding.check_id: r for r in report.findings}
    assert by_id["RIP-T1"].accepted
    assert not by_id["RIP-E1"].accepted and by_id["RIP-E1"].blocks


def test_renamed_secret_file_is_flagged_and_never_read(
    repo: Path, stage: Callable, monkeypatch: pytest.MonkeyPatch
) -> None:
    canary = "RIP_CANARY_" + "4d2e91"
    stage({".env": f"A=1\nTOKEN={canary}\nB=2\nC=3\nD=4\nE=5\n"})
    git(repo, "commit", "-q", "-m", "env")
    git(repo, "mv", ".env", "notes.txt")
    stage({"notes.txt": f"A=1\nTOKEN={canary}\nB=2\nC=3\nD=4\nE=6\n"})

    seen: list[bytes] = []
    real_run = subprocess.run

    def recording(*args: Any, **kwargs: Any) -> Any:
        result = real_run(*args, **kwargs)
        seen.append(result.stdout)
        return result

    monkeypatch.setattr(review_git.subprocess, "run", recording)

    report = _review(repo)

    s3 = [r for r in report.findings if r.finding.check_id == "RIP-S3"]
    assert len(s3) == 1
    assert ".env" in s3[0].finding.message and "notes.txt" in s3[0].finding.message
    assert report.exit_code == 1
    assert seen
    assert all(canary.encode() not in out for out in seen)


def test_copied_secret_file_is_flagged_and_never_read(
    repo: Path, stage: Callable, monkeypatch: pytest.MonkeyPatch
) -> None:
    canary = "RIP_CANARY_" + "7a1c05"
    original = f"A=1\nTOKEN={canary}\nB=2\nC=3\nD=4\nE=5\n"
    stage({".env": original})
    git(repo, "commit", "-q", "-m", "env")
    stage({".env": original.replace("E=5", "E=6"), "notes.txt": original})

    seen: list[bytes] = []
    real_run = subprocess.run

    def recording(*args: Any, **kwargs: Any) -> Any:
        result = real_run(*args, **kwargs)
        seen.append(result.stdout)
        return result

    monkeypatch.setattr(review_git.subprocess, "run", recording)

    assert [s.status[0] for s in review_git.list_staged(repo)] == ["M", "C"]
    report = _review(repo)

    s3 = [r for r in report.findings if r.finding.check_id == "RIP-S3"]
    assert any(".env" in r.finding.message and "notes.txt" in r.finding.message for r in s3)
    assert report.exit_code == 1
    assert all(canary.encode() not in out for out in seen)


def test_note_in_documentation_is_ignored(repo: Path, stage: Callable) -> None:
    stage({"docs/readme.md": f"# {NOTE} RIP-T1 {DASH} this is only documentation text\n"})

    report = _review(repo)

    assert report.findings == ()
    assert report.notes == 0


def test_unmatched_note_in_python_test_still_reported(repo: Path, stage: Callable) -> None:
    stage({"tests/test_a.py": f"# {NOTE} RIP-T1 {DASH} this is only documentation text\n"})

    assert _ids(_review(repo)) == ["RIP-NOTE"]


def test_minified_file_skips_code_checks_and_is_listed(repo: Path, stage: Callable) -> None:
    stage({"web/app.min.js": "function f(){try{x()}catch{}}\n"})

    report = _review(repo)

    assert report.findings == ()
    assert report.generated == ("web/app.min.js",)
    assert report.not_checked == {}
    assert report.checked_files == 0


def test_dist_file_skips_code_checks(repo: Path, stage: Callable) -> None:
    stage({"dist/app.js": "function f(){try{x()}catch{}}\n"})

    report = _review(repo)

    assert report.findings == ()
    assert report.generated == ("dist/app.js",)


def test_long_line_is_skipped_but_rest_of_file_checked(repo: Path, stage: Callable) -> None:
    long_line = "var a = '" + "x" * 1200 + "'; try { z(); } catch {}\n"
    stage({"web/hand.js": long_line + "try { y(); } catch {}\n"})

    report = _review(repo)

    assert [(r.finding.check_id, r.finding.line) for r in report.findings] == [
        ("RIP-E2", 2)
    ]
    assert report.generated == ()
    assert report.long_lines_skipped == 1
    assert report.checked_files == 1


def test_long_line_does_not_hide_python_except_pass(repo: Path, stage: Callable) -> None:
    long_line = "DATA = '" + "y" * 1200 + "'\n"
    stage({"app/mod.py": long_line + "try:\n    go()\nexcept:\n    pass\n"})

    report = _review(repo)

    assert _ids(report) == ["RIP-E2"]
    assert report.long_lines_skipped == 1


def test_long_line_does_not_hide_removed_assertions(repo: Path, stage: Callable) -> None:
    stage(
        {
            "tests/test_calc.py": "def test_add():\n"
            "    assert add(1, 2) == 3\n"
            "    assert add(2, 2) == 4\n"
        }
    )
    git(repo, "commit", "-q", "-m", "base")
    # 1,200+ characters that even contain the word "assert": skipped, so it
    # neither hides the file nor counts as an assertion added back.
    long_line = "    BLOB = '" + "assert " * 200 + "'\n"
    stage({"tests/test_calc.py": "def test_add():\n" + long_line})

    report = _review(repo, block=True)

    assert _ids(report) == ["RIP-T2"]
    assert report.exit_code == 1
    assert report.generated == ()
    assert report.long_lines_skipped == 1


def test_test_file_under_build_is_still_checked(repo: Path, stage: Callable) -> None:
    stage(
        {
            "build/tests/test_x.py": "import pytest\n\n\n"
            "@pytest.mark.skip\n"
            "def test_x():\n"
            "    assert run()\n"
        }
    )

    report = _review(repo)

    assert _ids(report) == ["RIP-T1"]
    assert report.generated == ()


def test_min_js_test_file_is_still_generated(repo: Path, stage: Callable) -> None:
    stage({"tests/vendor.min.js": "it.skip('x',()=>{})\n"})

    report = _review(repo)

    assert report.findings == ()
    assert report.generated == ("tests/vendor.min.js",)


def test_normal_file_empty_catch_still_fires(repo: Path, stage: Callable) -> None:
    stage({"web/app.js": "try { y(); } catch (e) {}\n"})

    assert _ids(_review(repo)) == ["RIP-E2"]


def test_example_file_in_build_still_gets_s2(repo: Path, stage: Callable) -> None:
    stage({"build/.env.example": "API_KEY=" + "s3cr3t-Pa55-" + "real\n"})

    assert _ids(_review(repo)) == ["RIP-S2"]


# --- a crash after the staged paths are known -------------------------------------


def _raise(error: Exception) -> Callable[..., Any]:
    def explode(*args: Any, **kwargs: Any) -> Any:
        raise error

    return explode


@pytest.mark.parametrize(
    ("target", "check"),
    [
        ("staged_change", "reading the change"),
        ("parse_diff", "reading the change"),
        ("_examples", "secrets in tests"),
        ("check_test_secrets", "secrets in tests"),
        ("check_example_values", "example files"),
        ("check_ordinary_keys", "keys in ordinary files"),
        ("_changes_non_test_code", "weakened tests and errors"),
        ("check_weakening", "weakened tests and errors"),
        ("parse_notes", "acceptance notes"),
        ("_matching_note", "acceptance notes"),
        ("_file_counts", "file counts"),
        ("long_added_lines", "file counts"),
    ],
)
def test_secret_file_blocks_when_a_later_step_crashes(
    repo: Path, stage: Callable, monkeypatch: pytest.MonkeyPatch, target: str, check: str
) -> None:
    # A finding a note could accept, so that matching notes has work to do.
    stage({".env": "A=1\n", "a.py": "x = 1  # type: ignore\n"})
    monkeypatch.setattr(engine, target, _raise(RuntimeError("boom")))

    report = review_staged(repo, block=False, accept_reviewed=False)

    assert report.exit_code == 1
    assert [f.finding.check_id for f in report.findings if f.blocks] == ["RIP-S3"]
    assert report.not_run == (NotRun(check, "RuntimeError"),)
    assert f"Did not run: {check} (RuntimeError)" in render_text(report)
    assert "boom" not in render_text(report) + render_json(report)


def test_secret_files_are_checked_before_any_content_is_read(
    repo: Path, stage: Callable, monkeypatch: pytest.MonkeyPatch
) -> None:
    stage({".env": "A=1\n", "a.py": "x = 1\n"})
    real_run = review_git.subprocess.run

    def only_names(command: list[str], **kwargs: Any) -> Any:
        if "rev-parse" in command or "--name-status" in command:
            return real_run(command, **kwargs)
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr(review_git.subprocess, "run", only_names)
    denied = _raise(review_git.GitError("git could not be started"))
    monkeypatch.setattr(review_git, "start_git", denied)

    report = _review(repo)

    assert report.exit_code == 1
    assert report.not_run == (
        NotRun("reading the change", "GitError"),
        NotRun("secrets in tests", "GitError"),
        NotRun("import rules", "GitError"),
    )


@pytest.mark.parametrize("block", [False, True])
def test_a_crashed_check_is_not_a_pass(
    repo: Path, stage: Callable, monkeypatch: pytest.MonkeyPatch, block: bool
) -> None:
    stage({"a.py": "x = 1\n"})
    monkeypatch.setattr(engine, "check_weakening", _raise(RuntimeError("boom")))

    assert _review(repo, block=block).exit_code == 2

    stage({".env.example": EXAMPLE, "tests/test_cfg.py": TEST_FILE})
    report = _review(repo, block=block)

    assert "RIP-S1" in _ids(report)  # the other checks still ran
    assert report.exit_code == (1 if block else 2)


def test_a_finding_blocks_when_its_note_cannot_be_read(
    repo: Path, stage: Callable, monkeypatch: pytest.MonkeyPatch
) -> None:
    stage({"web/a.test.js": SKIP_WITH_NOTE})
    monkeypatch.setattr(engine, "parse_notes", _raise(RuntimeError("boom")))

    report = _review(repo, block=True, accept=True)

    assert _ids(report) == ["RIP-T1"]
    assert report.exit_code == 1


def test_nothing_counts_as_checked_when_the_change_could_not_be_read(
    repo: Path, stage: Callable, monkeypatch: pytest.MonkeyPatch
) -> None:
    stage({"a.py": "x = 1\n"})
    monkeypatch.setattr(engine, "staged_change", _raise(RuntimeError("boom")))

    report = _review(repo)

    assert report.checked_files == 0
    assert report.exit_code == 2


def test_a_check_that_fails_twice_is_listed_once() -> None:
    not_run: list[NotRun] = []

    assert engine.run_check("example files", _raise(ValueError("a")), not_run, 7) == 7
    assert engine.run_check("example files", _raise(TypeError("b")), not_run, 8) == 8

    assert not_run == [NotRun("example files", "ValueError")]


def test_many_staged_secret_files_block(repo: Path) -> None:
    for number in range(1000):
        folder = repo / "certs" / f"area{number:04}"
        folder.mkdir(parents=True)
        (folder / "server.pem").write_text("key\n", encoding="utf-8")
    (repo / "a.py").write_text(
        "try:\n    go()\nexcept Exception:\n    pass\n", encoding="utf-8"
    )
    git(repo, "add", ".")

    report = _review(repo)

    assert report.exit_code == 1
    assert _ids(report).count("RIP-S3") == 1000
    assert "RIP-E2" in _ids(report)
    assert report.not_run == ()


def test_a_note_with_very_many_spaces_is_read_at_once(repo: Path, stage: Callable) -> None:
    marker = "rip: " + "accepted"
    stage(
        {
            "a.py": f"# {marker} {' ' * 60_000}x\n",
            "b.ts": f"// {marker} {'} ' * 30_000}x\n",
            "c.ts": f"// {marker} {'} ' * 30_000}\n",
        }
    )
    started = time.perf_counter()

    report = _review(repo)

    assert time.perf_counter() - started < 5
    assert [item.finding.check_id for item in report.findings] == ["RIP-NOTE"] * 3
