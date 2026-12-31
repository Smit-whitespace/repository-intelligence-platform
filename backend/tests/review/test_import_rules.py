"""RIP-B1 to B3 in ``rip review --staged``, in real git repositories."""

import json
import os
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from app.review import source_files
from app.review.engine import review_staged
from app.review.git import list_staged
from app.review.import_rules import check_import_rules
from app.review.models import Finding
from app.review.report import NotRun, ReviewReport, render_json, render_text
from tests.review.conftest import CONFLICTS, commit_and_conflict, git, stage_entry

BACKEND = Path(__file__).resolve().parents[2]
RULES = "rip-rules.toml"
NOTE = "# rip: " + "accepted RIP-B1 — moved out next week"

Stage = Callable[[dict[str, str]], None]


def rule(
    name: str = "Chat never indexes",
    files: tuple[str, ...] = ("chat/**",),
    cannot_import: tuple[str, ...] = ("index/**",),
    exceptions: tuple[str, ...] = (),
    reason: str = "ADR-0012",
) -> str:
    return (
        f"[[rule]]\nname = {json.dumps(name)}\nfiles = {json.dumps(files)}\n"
        f"cannot_import = {json.dumps(cannot_import)}\nexcept = {json.dumps(exceptions)}\n"
        f"reason = {json.dumps(reason)}\n"
    )


PROJECT = {
    RULES: rule(),
    "chat/__init__.py": "",
    "chat/service.py": "x = 1\n",
    "index/__init__.py": "",
    "index/writer.py": "class Writer: ...\n",
    "store/__init__.py": "",
}
FORBIDDEN = "from index.writer import Writer\n"


def commit(repo: Path) -> None:
    git(repo, "commit", "-qm", "x", "--no-verify")


@pytest.fixture
def project(repo: Path, stage: Stage) -> Path:
    stage(PROJECT)
    commit(repo)
    return repo


def review(repo: Path, *, block: bool = False, accept: bool = False) -> ReviewReport:
    return review_staged(repo, block=block, accept_reviewed=accept)


def rule_findings(report: ReviewReport) -> list[Finding]:
    return [f.finding for f in report.findings if f.finding.check_id.startswith("RIP-B")]


def places(report: ReviewReport) -> list[tuple[str, str, int | None, str]]:
    return [(f.check_id, f.path, f.line, f.side) for f in rule_findings(report)]


# --- RIP-B1: what counts as an import ---------------------------------------------


@pytest.mark.parametrize(
    ("text", "line"),
    [
        ("import index.writer\n", 1),
        ("import index.writer as w\n", 1),
        ("from index.writer import Writer\n", 1),
        ("from index import writer\n", 1),
        ("from ..index import writer\n", 1),
        ("from index.writer import (\n    Other,\n    Writer,\n)\n", 2),
        ("def run():\n    from index.writer import Writer\n", 2),
        (
            "from typing import TYPE_CHECKING\n"
            "if TYPE_CHECKING:\n    from index.writer import Writer\n",
            3,
        ),
        ('import importlib\nimportlib.import_module("index.writer")\n', 2),
    ],
)
def test_every_form_of_import_counts(
    repo: Path, stage: Stage, text: str, line: int
) -> None:
    # Below a folder, so that a relative import has somewhere to go.
    stage(
        {f"app/{path}": content for path, content in PROJECT.items() if path != RULES}
        | {
            RULES: rule(files=("app/chat/**",), cannot_import=("app/index/writer.py",)),
            "app/__init__.py": "",
            "pyproject.toml": "",
        }
    )
    commit(repo)
    # The absolute names are looked up from the top of the repository.
    text = text.replace("from index", "from app.index").replace("import index", "import app.index")
    text = text.replace('"index', '"app.index')

    stage({"app/chat/service.py": text})

    first = rule_findings(review(repo))[0]
    assert (first.check_id, first.path, first.line, first.side) == (
        "RIP-B1", "app/chat/service.py", line, "added",
    )


def test_a_use_through_the_package_counts(project: Path, stage: Stage) -> None:
    stage({RULES: rule(cannot_import=("index/writer.py",))})
    commit(project)

    stage({"chat/service.py": "import index\n\nindex.writer.Writer()\n"})

    assert places(review(project)) == [("RIP-B1", "chat/service.py", 3, "added")]


def test_a_name_passed_on_by_init_is_followed_to_its_file(project: Path, stage: Stage) -> None:
    stage(
        {
            RULES: rule(cannot_import=("index/writer.py",)),
            "index/__init__.py": "from index.inner import Writer\n",
            "index/inner/__init__.py": "from index.writer import Writer\n",
        }
    )
    commit(project)

    stage({"chat/service.py": "from index import Writer\n"})

    assert places(review(project)) == [("RIP-B1", "chat/service.py", 1, "added")]


def test_the_message_names_the_target_the_rule_and_the_reason(
    project: Path, stage: Stage
) -> None:
    stage({"chat/service.py": FORBIDDEN})

    assert [f.message for f in rule_findings(review(project))] == [
        'index/writer.py is not allowed here by your rule "Chat never indexes" (ADR-0012)'
    ]


def test_a_rule_without_a_reason_has_no_empty_brackets(repo: Path, stage: Stage) -> None:
    stage(PROJECT | {RULES: rule(reason=""), "chat/service.py": FORBIDDEN})

    assert rule_findings(review(repo))[0].message.endswith('your rule "Chat never indexes"')


def test_two_names_from_one_file_on_one_line_are_one_finding(
    project: Path, stage: Stage
) -> None:
    stage({"chat/service.py": "from index.writer import A, B\n"})

    assert len(rule_findings(review(project))) == 1


def test_an_allowed_import_and_a_file_in_except_are_silent(project: Path, stage: Stage) -> None:
    stage({RULES: rule(exceptions=("chat/setup.py",)), "chat/setup.py": "x = 1\n"})
    commit(project)

    stage({"chat/setup.py": FORBIDDEN, "chat/service.py": "import store\nimport json\n"})

    assert places(review(project)) == []


# --- RIP-B1: only what this commit broke --------------------------------------------


def test_an_old_import_that_was_reformatted_is_silent(project: Path, stage: Stage) -> None:
    stage({"chat/service.py": FORBIDDEN})
    commit(project)

    stage({"chat/service.py": "y = 2\nfrom index.writer import (\n    Writer,\n)\n"})

    assert places(review(project)) == []


def test_another_name_from_the_same_file_is_new(project: Path, stage: Stage) -> None:
    stage({"chat/service.py": FORBIDDEN})
    commit(project)

    stage({"chat/service.py": FORBIDDEN + "from index.writer import Other\n"})

    assert places(review(project)) == [("RIP-B1", "chat/service.py", 2, "added")]


def test_a_file_moved_into_a_forbidden_folder_is_reported_on_a_current_line(
    project: Path, stage: Stage
) -> None:
    stage({"store/helper.py": FORBIDDEN + "a = 1\nb = 2\nc = 3\n"})
    commit(project)

    git(project, "mv", "store/helper.py", "chat/helper.py")

    assert places(review(project)) == [("RIP-B1", "chat/helper.py", 1, "current")]
    assert "chat/helper.py:1 " in render_text(review(project))


def test_a_target_renamed_with_its_importer_and_the_rule_is_silent(
    project: Path, stage: Stage
) -> None:
    writer = "class Writer:\n    def write(self):\n        return 1\n"
    stage(
        {
            RULES: rule(cannot_import=("index/writer.py",)),
            "index/writer.py": writer,
            "chat/service.py": FORBIDDEN,
        }
    )
    commit(project)

    git(project, "mv", "index/writer.py", "store/writer.py")
    stage(
        {
            RULES: rule(cannot_import=("store/writer.py",)),
            "chat/service.py": "from store.writer import Writer\n",
        }
    )

    assert places(review(project)) == []


def test_a_rule_added_over_an_old_import_is_silent(project: Path, stage: Stage) -> None:
    stage({RULES: rule("Other", files=("store/**",)), "chat/service.py": FORBIDDEN})
    commit(project)

    stage({RULES: rule("Other", files=("store/**",)) + rule(), "chat/service.py": FORBIDDEN + "\n"})

    assert places(review(project)) == []


def test_a_rule_loosened_with_the_import_it_was_loosened_for_reports_both(
    project: Path, stage: Stage
) -> None:
    stage({RULES: rule(exceptions=("chat/service.py",)), "chat/service.py": FORBIDDEN})

    assert places(review(project)) == [
        ("RIP-B1", "chat/service.py", 1, "added"),
        ("RIP-B2", RULES, None, "file"),
    ]


def test_with_no_commit_yet_everything_is_new(repo: Path, stage: Stage) -> None:
    stage(PROJECT | {"chat/service.py": FORBIDDEN})

    report = review(repo)

    assert places(report) == [("RIP-B1", "chat/service.py", 1, "added")]
    assert report.not_run == ()


def test_the_staged_version_is_judged_not_the_working_copy(project: Path, stage: Stage) -> None:
    stage({"chat/service.py": FORBIDDEN})
    (project / "chat/service.py").write_text("x = 1\n", encoding="utf-8")
    (project / "chat/__init__.py").write_text(FORBIDDEN, encoding="utf-8")

    assert places(review(project)) == [("RIP-B1", "chat/service.py", 1, "added")]


def test_a_deleted_file_breaks_nothing(project: Path, stage: Stage) -> None:
    stage({"chat/service.py": FORBIDDEN, "chat/other.py": "x = 1\n"})
    commit(project)

    git(project, "rm", "-q", "chat/service.py")

    assert places(review(project)) == []


# --- getting past RIP-B1 ---------------------------------------------------------------


@pytest.mark.parametrize("text", [f"{NOTE}\n{FORBIDDEN}", FORBIDDEN.replace("\n", f"  {NOTE}\n")])
def test_a_note_accepts_an_added_import(project: Path, stage: Stage, text: str) -> None:
    stage({"chat/service.py": text})

    assert review(project).findings[0].self_accepted
    assert review(project, block=True).exit_code == 1
    assert review(project, block=True, accept=True).exit_code == 0


def test_a_note_accepts_an_import_on_a_current_line(project: Path, stage: Stage) -> None:
    stage({"store/helper.py": FORBIDDEN + "a = 1\nb = 2\nc = 3\n"})
    commit(project)
    git(project, "mv", "store/helper.py", "chat/helper.py")
    stage({"chat/helper.py": f"{NOTE}\n{FORBIDDEN}a = 1\nb = 2\nc = 3\n"})

    report = review(project, block=True, accept=True)

    assert places(report) == [("RIP-B1", "chat/helper.py", 2, "current")]
    assert report.findings[0].self_accepted
    assert report.exit_code == 0


def test_rips_own_review_folder_is_judged_and_can_be_accepted(repo: Path, stage: Stage) -> None:
    own = "backend/app/review/x.py"
    stage(
        {
            RULES: rule(files=("backend/app/review/**",), cannot_import=("index/**",)),
            "index/__init__.py": "",
            "index/writer.py": "",
            own: FORBIDDEN,
        }
    )
    assert places(review(repo)) == [("RIP-B1", own, 1, "added")]
    assert review(repo, block=True, accept=True).exit_code == 1

    stage({own: f"{NOTE}\n{FORBIDDEN}"})

    accepted = review(repo, block=True, accept=True)
    assert [f.self_accepted for f in accepted.findings] == [True]
    assert accepted.exit_code == 0


# --- RIP-B2 ----------------------------------------------------------------------------


@pytest.mark.parametrize("change", ["deleted", "renamed", "loosened"])
def test_a_loosened_rule_blocks_until_it_is_reviewed(
    project: Path, stage: Stage, change: str
) -> None:
    if change == "deleted":
        git(project, "rm", "-q", RULES)
    elif change == "renamed":
        git(project, "mv", RULES, "old-rules.toml")
    else:
        stage({RULES: rule(exceptions=("chat/service.py",))})

    report = review(project, block=True)

    assert [(f.check_id, f.path, f.line, f.message) for f in rule_findings(report)] == [
        (
            "RIP-B2", RULES, None,
            'your rule "Chat never indexes" was loosened; read the change to rip-rules.toml',
        )
    ]
    assert report.exit_code == 1
    assert review(project, block=True, accept=True).exit_code == 0
    assert review(project).exit_code == 0


def test_a_comment_or_a_split_rule_does_not_loosen(project: Path, stage: Stage) -> None:
    stage(
        {
            RULES: "# why\n"
            + rule("One", files=("chat/service.py",))
            + rule("Two", files=("chat/__init__.py",))
        }
    )

    assert places(review(project)) == []


def test_moving_a_file_out_of_a_rule_is_not_loosening(project: Path) -> None:
    git(project, "mv", "chat/service.py", "store/service.py")

    assert places(review(project)) == []


# --- RIP-B3 ----------------------------------------------------------------------------


def test_a_broken_rules_file_cannot_be_accepted(repo: Path, stage: Stage) -> None:
    stage(PROJECT | {RULES: rule().replace("files", "fils")})

    report = review(repo, block=True, accept=True)

    assert [f.message for f in rule_findings(report)] == [
        'rule "Chat never indexes" has a key RIP does not know: "fils"',
        'rule "Chat never indexes" has no "files"',
    ]
    assert places(report)[0] == ("RIP-B3", RULES, None, "file")
    assert report.exit_code == 1
    assert review(repo).exit_code == 0


def test_a_target_renamed_without_the_rule_makes_the_rule_dead(
    project: Path, stage: Stage
) -> None:
    stage({RULES: rule(cannot_import=("index/writer.py",)), "index/writer.py": "a = 1\nb = 2\n"})
    commit(project)

    git(project, "mv", "index/writer.py", "index/indexer.py")

    assert [(f.check_id, f.message) for f in rule_findings(review(project))] == [
        (
            "RIP-B3",
            'no file matches "cannot_import" of rule "Chat never indexes": "index/writer.py"',
        )
    ]


def test_a_rules_file_that_is_not_text_is_a_problem(repo: Path, stage: Stage) -> None:
    stage(PROJECT | {RULES: "a\0b"})

    assert [(f.check_id, f.message) for f in rule_findings(review(repo))] == [
        ("RIP-B3", "rip-rules.toml could not be read: not text")
    ]


def test_a_rules_file_that_is_too_large_or_a_link_says_so(repo: Path, stage: Stage) -> None:
    stage(PROJECT | {RULES: rule() + "#" * 1_000_000})
    assert [f.message for f in rule_findings(review(repo))] == [
        "rip-rules.toml could not be read: larger than 1 MB"
    ]

    stage_entry(repo, "120000", RULES, ".env")
    assert [f.message for f in rule_findings(review(repo))] == [
        "rip-rules.toml could not be read: a link"
    ]


@pytest.mark.parametrize("kind", ["submodule", "link", "secret-like name", "example"])
def test_a_path_rip_does_not_read_is_not_a_dead_pattern(
    repo: Path, stage: Stage, kind: str
) -> None:
    if kind == "submodule":
        stage(PROJECT | {RULES: rule(cannot_import=("vendor/**",))})
        stage_entry(repo, "160000", "vendor/lib")
    elif kind == "link":
        stage(PROJECT | {RULES: rule(cannot_import=("index/link.py",))})
        stage_entry(repo, "120000", "index/link.py", "writer.py")
    elif kind == "secret-like name":
        stage(
            PROJECT
            | {RULES: rule(cannot_import=("index/id_rsa_loader.py",)), "index/id_rsa_loader.py": ""}
        )
    else:
        stage(PROJECT | {RULES: rule(files=("chat/.env",)), "chat/.env": "A=1\n"})
    # Committed, because a staged secret file stops the check before the rules.
    commit(repo)
    stage({"store/a.py": "x = 1\n"})

    report = review(repo, block=True)

    assert places(report) == []
    assert report.exit_code == 0


def test_an_import_of_a_file_rip_does_not_read_still_breaks_the_rule(
    repo: Path, stage: Stage
) -> None:
    stage(PROJECT | {"index/id_rsa_loader.py": ""})
    commit(repo)

    stage({"chat/service.py": "from index import id_rsa_loader\n"})

    assert "index/id_rsa_loader.py" in [f.message.split()[0] for f in rule_findings(review(repo))]


def test_a_staged_source_file_rip_does_not_read_is_named(project: Path) -> None:
    stage_entry(project, "120000", "chat/link.py", "service.py")

    report = review(project)

    assert [(item.path, item.what) for item in report.not_followed] == [("chat/link.py", "a link")]


def test_removing_a_rule_about_a_submodule_is_loosening(repo: Path, stage: Stage) -> None:
    stage(PROJECT | {RULES: rule(cannot_import=("vendor/**",))})
    stage_entry(repo, "160000", "vendor/lib")
    commit(repo)

    git(repo, "rm", "-q", "--cached", RULES)

    assert places(review(repo)) == [("RIP-B2", RULES, None, "file")]


@pytest.mark.parametrize("change", ["deleted", "edited"])
def test_old_rules_that_cannot_be_read_are_not_a_pass(
    repo: Path, stage: Stage, change: str
) -> None:
    stage(PROJECT | {RULES: rule() + "#" * 1_000_000})
    commit(repo)

    if change == "deleted":
        git(repo, "rm", "-q", RULES)
    else:
        stage({RULES: rule("Other", files=("store/**",))})
    stage({"chat/service.py": FORBIDDEN})

    report = review(repo)

    assert report.not_run == (
        NotRun(
            "import rules",
            "the rip-rules.toml before this change could not be read: larger than 1 MB",
        ),
    )
    assert report.exit_code == 2


def test_a_file_with_no_active_rule_is_only_mentioned(repo: Path, stage: Stage) -> None:
    stage(PROJECT | {RULES: "# nothing yet\n"})

    report = review(repo, block=True)

    assert [(f.check_id, f.message, f.informational) for f in rule_findings(report)] == [
        ("RIP-B3", "rip-rules.toml has no active rule", True)
    ]
    assert report.exit_code == 0


# --- what could not be followed -----------------------------------------------------------


def test_what_could_not_be_followed_is_listed_and_changes_nothing(
    project: Path, stage: Stage
) -> None:
    stage(
        {
            "chat/broken.py": "def (:\n",
            "chat/service.py": "x = 1\nfrom .gone.x import y\n",
            "chat/binary.py": "a\0b",
        }
    )
    (project / "chat/latin.py").write_bytes(b"name = '\xe9'\n" + FORBIDDEN.encode())
    git(project, "add", "chat/latin.py")

    report = review(project, block=True)

    assert json.loads(render_json(report))["not_followed"] == [
        {"path": "chat/binary.py", "line": None, "what": "not text"},
        {"path": "chat/broken.py", "line": None, "what": "syntax this Python cannot read"},
        {"path": "chat/service.py", "line": 2, "what": "from .gone.x import y"},
    ]
    text = render_text(report)
    assert "chat/broken.py  syntax this Python cannot read" in text
    assert "chat/service.py:2  from .gone.x import y" in text
    # A byte that is not UTF-8 hides nothing: the import after it is still found.
    assert places(report) == [("RIP-B1", "chat/latin.py", 2, "added")]


def test_the_text_lists_ten_and_counts_the_rest(project: Path, stage: Stage) -> None:
    stage({"chat/service.py": "".join(f"from .gone{n} import y\n" for n in range(13))})

    report = review(project)

    assert len(report.not_followed) == 13
    assert render_text(report).count("from .gone") == 10
    assert "and 3 more" in render_text(report)


# --- merge conflicts ----------------------------------------------------------------------


@pytest.mark.parametrize("kind", CONFLICTS)
def test_a_file_in_a_conflict_does_not_hide_the_others(
    repo: Path, stage: Stage, kind: str
) -> None:
    stage(PROJECT)
    commit_and_conflict(repo, kind, "chat/service.py", "x = 1\n")
    stage({"chat/other.py": FORBIDDEN})

    report = review(repo, block=True)

    assert report.not_run == ()
    assert places(report) == [("RIP-B1", "chat/other.py", 1, "added")]
    assert [(item.path, item.what) for item in report.not_followed] == [
        ("chat/service.py", "an unresolved merge conflict")
    ]
    assert report.exit_code == 1


@pytest.mark.parametrize("kind", CONFLICTS)
def test_the_rules_file_in_a_conflict_is_a_problem(repo: Path, stage: Stage, kind: str) -> None:
    stage(PROJECT)
    commit_and_conflict(repo, kind, RULES, rule())
    stage({"chat/other.py": FORBIDDEN})

    report = review(repo, block=True)

    assert report.not_run == ()
    assert "rip-rules.toml could not be read: an unresolved merge conflict" in [
        f.message for f in rule_findings(report)
    ]
    # The rules in HEAD still count, if there are any.
    in_head = "2" in CONFLICTS[kind]
    assert ("RIP-B1", "chat/other.py", 1, "added") in places(report) or not in_head
    assert report.exit_code == 1


# --- when nothing runs, and when it breaks ------------------------------------------------


def test_without_a_rules_file_nothing_runs(
    repo: Path, stage: Stage, monkeypatch: pytest.MonkeyPatch
) -> None:
    stage({"chat/service.py": "def (:\n", "docs/rip-rules.toml": rule()})
    # Importing any of these now raises.
    for name in ("rules", "resolver", "python_reader"):
        monkeypatch.setitem(sys.modules, f"app.graph.{name}", None)

    report = review(repo)

    assert report.findings == () and report.not_run == () and report.not_followed == ()


def test_a_staged_secret_file_skips_the_check(project: Path, stage: Stage) -> None:
    stage({".env": "A=1\n", "chat/service.py": FORBIDDEN})

    report = review(project)

    assert places(report) == []
    assert report.not_run == tuple(
        NotRun(check, "a staged secret file already blocks this commit")
        for check in ("import rules", "removed names")
    )
    assert report.exit_code == 1


def test_a_crash_inside_leaves_the_other_findings(
    project: Path, stage: Stage, monkeypatch: pytest.MonkeyPatch
) -> None:
    stage({"chat/service.py": "x = 1  # type: ignore\n"})

    def explode(*args: Any, **kwargs: Any) -> Any:
        raise RuntimeError("boom")

    monkeypatch.setattr(source_files, "_syntax", explode)

    report = review(project)

    assert [f.finding.check_id for f in report.findings] == ["RIP-E1"]
    assert report.not_run == (
        NotRun("import rules", "RuntimeError"),
        NotRun("removed names", "RuntimeError"),
    )
    assert report.exit_code == 2


def test_init_files_are_read_together(
    project: Path, stage: Stage, monkeypatch: pytest.MonkeyPatch
) -> None:
    """One git round for all of them, not one for each: the hook has to stay fast."""

    names = [f"part{number}" for number in range(6)]
    stage({f"index/{name}/__init__.py": "from index.writer import X\n" for name in names})
    commit(project)
    stage({"chat/service.py": "".join(f"from index.{name} import X\n" for name in names)})
    calls: list[list[str]] = []
    real = source_files.read_blobs

    def counted(repo: Path, wanted: dict[str, str], *more: Any) -> Any:
        calls.append(list(wanted))
        return real(repo, wanted, *more)

    monkeypatch.setattr(source_files, "read_blobs", counted)

    result = check_import_rules(project, list_staged(project), [])

    assert len(result.findings) == 12  # each __init__.py, and the file behind it
    assert len(calls) == 3


def test_the_real_command_loads_no_heavy_module(project: Path, stage: Stage) -> None:
    stage({"chat/service.py": FORBIDDEN})

    result = subprocess.run(
        [sys.executable, "-X", "importtime", "-m", "app.cli", "review", "--staged", "--block"],
        cwd=project,
        env={**os.environ, "PYTHONPATH": str(BACKEND)},
        capture_output=True,
        check=False,
    )

    assert result.returncode == 1
    assert b"RIP-B1" in result.stdout
    loaded = {
        line.split("|")[-1].strip()
        for line in result.stderr.decode("utf-8", "replace").splitlines()
        if "|" in line
    }
    assert "app.graph.rules" in loaded
    heavy = ("pydantic", "pathspec", "chromadb", "fastapi", "ollama", "tiktoken", "tree_sitter")
    assert [name for name in loaded if name.startswith(heavy)] == []
