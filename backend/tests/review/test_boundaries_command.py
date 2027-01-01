"""``rip boundaries``: every tracked file against the rules, and its exit codes."""

import subprocess
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from app.cli import main
from app.graph.rules import STARTER
from app.review import git as review_git
from tests.review.conftest import CONFLICTS, commit_and_conflict, git, stage_entry
from tests.review.test_import_rules import FORBIDDEN, NOTE, PROJECT, RULES, rule

Stage = Callable[[dict[str, str]], None]


@pytest.fixture
def run(
    repo: Path, monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture[str]
) -> Callable[..., tuple[int, str]]:
    monkeypatch.chdir(repo)

    def _run(*args: str) -> tuple[int, str]:
        code = main(["boundaries", *args])
        out, err = capfd.readouterr()
        assert err == ""
        return code, out.replace("\r\n", "\n")

    return _run


Run = Callable[..., tuple[int, str]]


def test_every_rule_holds(stage: Stage, run: Run) -> None:
    stage(PROJECT | {RULES: rule() + rule("Store stands alone", files=("store/**",))})

    assert run() == (
        0,
        "2 rules, 0 broken.\n"
        "  Chat never indexes  checked 2 files\n"
        "  Store stands alone  checked 1 file\n",
    )


def test_a_broken_rule_exits_1_and_ignores_notes(stage: Stage, run: Run) -> None:
    stage(PROJECT | {"chat/service.py": f"{NOTE}\n{FORBIDDEN}"})

    code, out = run()

    assert code == 1
    assert out == (
        'RIP-B1  chat/service.py:2  index/writer.py is not allowed here by your rule '
        '"Chat never indexes" (ADR-0012)\n'
        "\n"
        "1 rule, 1 broken.\n"
        "  Chat never indexes  checked 2 files\n"
    )


def test_an_old_import_is_reported_too(repo: Path, stage: Stage, run: Run) -> None:
    stage(PROJECT | {"chat/service.py": FORBIDDEN})
    git(repo, "commit", "-qm", "x", "--no-verify")

    assert run()[0] == 1


def test_the_rows_are_in_order(stage: Stage, run: Run) -> None:
    names = [f"chat/m{number:02}.py" for number in range(20)]
    stage(PROJECT | {name: FORBIDDEN + "from .gone.x import y\n" for name in names})

    out = run()[1]

    assert [line.split()[1] for line in out.splitlines() if line.startswith("RIP-B1")] == [
        f"{name}:1" for name in names
    ]
    assert [line.split()[0] for line in out.splitlines() if "from .gone" in line] == [
        f"{name}:2" for name in names
    ]


def test_no_rules_file(run: Run) -> None:
    assert run() == (
        2,
        'No rip-rules.toml here. Run "rip boundaries --init" to create one.\n',
    )


def test_init_writes_a_file_that_is_not_active_yet(repo: Path, run: Run) -> None:
    code, out = run("--init")

    assert code == 0
    assert "rip-rules.toml" in out
    assert (repo / RULES).read_bytes() == STARTER.encode("utf-8")

    code, out = run()  # nothing is staged, and there is no commit yet
    assert code == 2
    assert "rip-rules.toml has no active rule" in out


def test_init_never_overwrites(repo: Path, run: Run) -> None:
    (repo / RULES).write_text("mine\n", encoding="utf-8")

    code, out = run("--init")

    assert code == 2
    assert "already exists" in out
    assert (repo / RULES).read_text(encoding="utf-8") == "mine\n"


def test_the_rules_come_from_the_working_copy_and_the_code_from_the_index(
    repo: Path, stage: Stage, run: Run
) -> None:
    stage({path: text for path, text in PROJECT.items() if path != RULES})
    (repo / RULES).write_text(rule(), encoding="utf-8")
    (repo / "chat/service.py").write_text(FORBIDDEN, encoding="utf-8")

    assert run()[0] == 0

    git(repo, "add", "chat/service.py")
    assert run()[0] == 1


def test_a_subfolder_uses_the_top_of_the_repository(
    repo: Path, stage: Stage, run: Run, monkeypatch: pytest.MonkeyPatch
) -> None:
    stage(PROJECT | {"chat/service.py": FORBIDDEN})
    monkeypatch.chdir(repo / "chat")

    code, out = run()

    assert code == 1
    assert "chat/service.py:1" in out
    assert "already exists" in run("--init")[1]


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        (rule().replace("files", "fils"), 'has a key RIP does not know: "fils"'),
        ("[[rule", "is not valid TOML"),
        (rule(cannot_import=("gone/**",)), 'no file matches "cannot_import"'),
        ("# none\n", "has no active rule"),
    ],
)
def test_rules_that_do_not_work_exit_2(
    stage: Stage, run: Run, text: str, expected: str
) -> None:
    stage(PROJECT | {RULES: text})

    code, out = run()

    assert code == 2
    assert expected in out


def test_a_broken_rule_beside_a_problem_exits_1_and_prints_both(stage: Stage, run: Run) -> None:
    stage(PROJECT | {RULES: rule() + rule("Dead", files=("gone/**",)), "chat/service.py": FORBIDDEN})

    code, out = run()

    assert code == 1
    assert "RIP-B1" in out
    assert 'no file matches "files" of rule "Dead": "gone/**"' in out


def test_an_unreadable_file_counts_only_under_a_rule(stage: Stage, run: Run) -> None:
    stage(PROJECT | {"store/old.py": "print 'x'\n"})
    code, out = run()
    assert code == 0
    assert "1 file could not be read:\n  store/old.py  syntax this Python cannot read\n" in out

    stage({RULES: rule(exceptions=("chat/old.py",)), "chat/old.py": "print 'x'\n"})
    assert run()[0] == 0

    stage({RULES: rule()})
    code, out = run()
    assert code == 2
    assert "chat/old.py  syntax this Python cannot read" in out


def test_an_import_that_cannot_be_followed_changes_nothing(stage: Stage, run: Run) -> None:
    stage(PROJECT | {"chat/service.py": "from .gone.x import y\n"})

    code, out = run()

    assert code == 0
    assert "1 import could not be followed:\n  chat/service.py:1  from .gone.x import y\n" in out


def test_a_file_in_a_merge_conflict_is_not_a_pass(repo: Path, stage: Stage, run: Run) -> None:
    stage(PROJECT)
    git(repo, "commit", "-qm", "base", "--no-verify")
    git(repo, "checkout", "-qb", "other")
    stage({"chat/service.py": "x = 2\n"})
    git(repo, "commit", "-qm", "other", "--no-verify")
    git(repo, "checkout", "-q", "-")
    stage({"chat/service.py": "x = 3\n"})
    git(repo, "commit", "-qm", "ours", "--no-verify")
    subprocess.run(["git", "-C", str(repo), "merge", "other"], capture_output=True, check=False)

    code, out = run()

    assert code == 2
    assert "chat/service.py  an unresolved merge conflict" in out


@pytest.mark.parametrize("kind", CONFLICTS)
def test_a_file_in_a_conflict_does_not_hide_a_broken_rule(
    repo: Path, stage: Stage, run: Run, kind: str
) -> None:
    stage(PROJECT)
    commit_and_conflict(repo, kind, "chat/service.py", "x = 1\n")
    stage({"chat/other.py": FORBIDDEN})

    code, out = run()

    assert code == 1
    assert "RIP-B1  chat/other.py:1" in out
    assert out.count("chat/service.py  an unresolved merge conflict") == 1


def test_a_target_in_a_merge_conflict_is_not_a_dead_pattern(
    repo: Path, stage: Stage, run: Run
) -> None:
    stage(PROJECT | {RULES: rule(cannot_import=("index/writer.py",))})
    git(repo, "commit", "-qm", "base", "--no-verify")
    git(repo, "checkout", "-qb", "other")
    stage({"index/writer.py": "x = 2\n"})
    git(repo, "commit", "-qm", "other", "--no-verify")
    git(repo, "checkout", "-q", "-")
    stage({"index/writer.py": "x = 3\n", "chat/service.py": FORBIDDEN})
    git(repo, "commit", "-qm", "ours", "--no-verify")
    subprocess.run(["git", "-C", str(repo), "merge", "other"], capture_output=True, check=False)

    code, out = run()

    assert code == 1
    assert "RIP-B1  chat/service.py:1" in out
    assert "no file matches" not in out


@pytest.mark.parametrize(
    ("kind", "path", "reason"),
    [
        ("secret-like name", "chat/id_rsa_loader.py", "a secret-like name, which RIP never reads"),
        ("from a secret", "chat/conf.py", "part of a change to a secret file"),
        ("link", "chat/link.py", "a link"),
    ],
)
def test_a_source_file_rip_refuses_is_not_a_pass(
    repo: Path,
    stage: Stage,
    run: Run,
    monkeypatch: pytest.MonkeyPatch,
    kind: str,
    path: str,
    reason: str,
) -> None:
    hidden = "# do not read\n" + FORBIDDEN
    if kind == "link":
        stage(PROJECT)
        stage_entry(repo, "120000", path, hidden)
    elif kind == "from a secret":
        stage(PROJECT | {"chat/.env": hidden})
        git(repo, "commit", "-qm", "x", "--no-verify")
        git(repo, "mv", "chat/.env", path)
    else:
        stage(PROJECT | {path: hidden})
        git(repo, "commit", "-qm", "x", "--no-verify")
    answers: list[bytes] = []
    real_run = review_git.subprocess.run

    def recorded(*args: Any, **kwargs: Any) -> Any:
        completed = real_run(*args, **kwargs)
        answers.append(completed.stdout)
        return completed

    monkeypatch.setattr(review_git.subprocess, "run", recorded)

    code, out = run()

    assert code == 2
    assert f"1 file could not be read:\n  {path}  {reason}\n" in out
    assert not any(b"do not read" in answer for answer in answers)

    stage({RULES: rule(exceptions=(path,))})
    assert run()[0] == 0


@pytest.mark.parametrize(
    ("content", "reason"),
    [
        (rule().encode() + b"#" * 1_000_000, "larger than 1 MB"),
        (b"a\0b", "not text"),
        (None, "a folder"),
    ],
    ids=["too large", "not text", "folder"],
)
def test_a_rules_file_that_cannot_be_read_says_why(
    repo: Path, stage: Stage, run: Run, content: bytes | None, reason: str
) -> None:
    stage({path: text for path, text in PROJECT.items() if path != RULES})
    if content is None:
        (repo / RULES).mkdir()
    else:
        (repo / RULES).write_bytes(content)

    assert run() == (
        2, f"1 problem in rip-rules.toml:\n  rip-rules.toml could not be read: {reason}\n"
    )


def test_a_rules_file_that_may_not_be_opened_says_why(
    repo: Path, stage: Stage, run: Run, monkeypatch: pytest.MonkeyPatch
) -> None:
    stage(PROJECT)

    def refuse(*args: Any, **kwargs: Any) -> Any:
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr(Path, "open", refuse)

    code, out = run()

    assert code == 2
    assert "rip-rules.toml could not be read: it could not be opened (PermissionError)" in out


def test_a_rule_about_files_rip_cannot_read_says_so(stage: Stage, run: Run) -> None:
    stage(PROJECT | {"web/a.go": "package a\n", RULES: rule(files=("web/**",))})

    assert "  Chat never indexes  checked no Python, TypeScript or JavaScript file\n" in run()[1]


def test_a_rules_file_that_is_a_link_is_not_followed(
    repo: Path, stage: Stage, run: Run
) -> None:
    stage(PROJECT)
    (repo / ".env").write_text("SECRET_NAME = 1\n", encoding="utf-8")
    (repo / RULES).unlink()
    try:
        (repo / RULES).symlink_to(repo / ".env")
    except OSError:
        pytest.skip("this account may not create links")

    code, out = run()

    assert code == 2
    assert "SECRET_NAME" not in out


def test_a_name_cannot_move_the_cursor(stage: Stage, run: Run) -> None:
    stage(PROJECT | {RULES: rule("a\x1b[2Kb"), "chat/service.py": FORBIDDEN})

    out = run()[1]

    assert "\x1b" not in out
    assert "\\x1b" in out


def test_outside_a_repository(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.chdir(tmp_path)

    assert main(["boundaries"]) == 2
    assert "not a git repository" in capsys.readouterr().err
