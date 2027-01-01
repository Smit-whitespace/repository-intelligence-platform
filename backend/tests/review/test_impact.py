"""``rip review --staged --impact`` in real git repositories, and its text."""

import json
import os
import subprocess
import sys
import time
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from app.cli import main
from app.graph.impact import ImpactItem, ImpactPlace
from app.graph.resolver import NotFollowed
from app.graph.wording import MAY_BE_INCOMPLETE
from app.review.git import GitError, untracked_files
from app.review.impact import StagedImpact as Impact
from app.review.impact import impact_data, render_impact, staged_impact
from tests.review.conftest import commit_and_conflict, git, stage_entry

Stage = Callable[[dict[str, str]], None]

BACKEND = Path(__file__).resolve().parents[2]

SERVICE = "class Service:\n    def __init__(self, store): ...\n"
NEW_SERVICE = SERVICE.replace("store", "store, checker")
CALLER = "from app.service import Service\n\n\ndef go(store):\n    Service(store)\n"
PROJECT = {
    "app/service.py": SERVICE,
    "app/a.py": CALLER,
    "app/b.py": CALLER,
    "tests/test_c.py": CALLER,
}
FIXED = CALLER.replace("Service(store)", "Service(store, 1)")

NOTHING = Impact((), (), 0, (), (), (), 0)
NOT_COMPARED = (
    "Uses of the changed code: not looked for, because RIP could not compare any changed file.\n"
)
NO_SOURCE = (
    "Uses of the changed code: not looked for, because no Python, TypeScript or JavaScript "
    "file is staged.\n"
)
CLEAN = "Uses of the changed code: nothing removed is still used, and no call needs to change."


@pytest.fixture
def project(repo: Path, stage: Stage, monkeypatch: pytest.MonkeyPatch) -> Path:
    stage(PROJECT)
    git(repo, "commit", "-qm", "first")
    monkeypatch.chdir(repo)
    return repo


def write(repo: Path, path: str, text: str) -> None:
    (repo / path).write_text(text, encoding="utf-8")


def places(impact: Impact) -> list[tuple[str, list[str]]]:
    return [
        (item.name, [f"{place.path}:{place.line}" for place in item.places])
        for item in impact.items
    ]


def text_of(repo: Path, *, show_all: bool = False) -> str:
    return render_impact(staged_impact(repo), show_all=show_all)


# --- what git says ----------------------------------------------------------


def test_callers_that_were_not_updated(project: Path, stage: Stage) -> None:
    stage({"app/service.py": NEW_SERVICE, "app/a.py": FIXED})

    [item] = staged_impact(project).items

    assert (item.name, item.what) == ("Service(...)", 'now requires "checker"')
    assert [place.path for place in item.places] == ["app/b.py", "tests/test_c.py"]
    assert item.already_updated == 1


def test_a_caller_fixed_but_not_staged_has_its_note(project: Path, stage: Stage) -> None:
    stage({"app/service.py": NEW_SERVICE})
    write(project, "app/a.py", FIXED)

    [item] = staged_impact(project).items

    assert [place.note for place in item.places] == [
        "changed in your working copy, not staged",
        None,
        None,
    ]
    assert "app/a.py:5" in text_of(project)
    assert "  changed in your working copy, not staged\n" in text_of(project)


def test_a_file_staged_in_part_is_judged_as_staged(project: Path, stage: Stage) -> None:
    stage({"app/service.py": NEW_SERVICE})
    write(project, "app/service.py", SERVICE)
    assert len(staged_impact(project).items) == 1

    stage({"app/service.py": SERVICE + "\nX = 1\n"})
    write(project, "app/service.py", NEW_SERVICE)
    assert staged_impact(project).items == ()


def test_a_repository_without_a_commit(repo: Path, stage: Stage) -> None:
    stage(PROJECT)

    impact = staged_impact(repo)

    assert (impact.items, impact.others) == ((), ())


def test_a_moved_file(project: Path, stage: Stage) -> None:
    git(project, "mv", "app/service.py", "app/services.py")

    [item] = staged_impact(project).items
    assert (item.path, item.name, item.what) == ("app/service.py", "Service", "was removed")
    assert [place.path for place in item.places] == ["app/a.py", "app/b.py", "tests/test_c.py"]

    stage(
        {
            path: PROJECT[path].replace("app.service", "app.services")
            for path in ("app/a.py", "app/b.py", "tests/test_c.py")
        }
    )
    assert staged_impact(project).items == ()


def test_a_copy_is_a_new_file(project: Path, stage: Stage) -> None:
    stage({"app/copy.py": SERVICE, "app/service.py": SERVICE + "\nX = 1\n"})

    assert staged_impact(project).items == ()


def test_a_deleted_file(project: Path) -> None:
    git(project, "rm", "-q", "app/service.py")

    assert places(staged_impact(project)) == [
        ("Service", ["app/a.py:1", "app/b.py:1", "tests/test_c.py:1"])
    ]


def test_untracked_source_files_are_counted(project: Path, stage: Stage) -> None:
    write(project, ".gitignore", "ignored.py\n")
    for name in ("new.py", "new.ts", "notes.md", "ignored.py"):
        write(project, name, "x\n")
    stage({"app/service.py": NEW_SERVICE})

    assert staged_impact(project).untracked == 2
    assert set(untracked_files(project)) == {".gitignore", "new.py", "new.ts", "notes.md"}
    assert "Not looked at: 2 untracked files.\n" in text_of(project)


def test_nothing_is_read_when_no_source_file_is_staged(
    project: Path, stage: Stage, monkeypatch: pytest.MonkeyPatch
) -> None:
    def refuse(*args: object) -> None:
        raise AssertionError("no file has to be read")

    monkeypatch.setattr("app.review.impact.read_blobs", refuse)
    stage({"notes.md": "x\n"})

    assert staged_impact(project).items == ()


def test_typescript_with_an_alias_from_a_file_of_another_name(repo: Path, stage: Stage) -> None:
    aliases = '{"compilerOptions": {"paths": {"@/*": ["./src/*"]}}}'
    stage(
        {
            "web/tsconfig.json": '{"extends": "./shared/names.json"}',
            "web/shared/names.json": aliases.replace("./src", "../src"),
            "web/src/run.ts": "export function run(a: string) {}\n",
            "web/src/user.ts": 'import { run } from "@/run";\nrun("a");\n',
        }
    )
    git(repo, "commit", "-qm", "first")
    stage({"web/src/run.ts": "export function run(a: string, { b }: { b: string }) {}\n"})

    impact = staged_impact(repo)

    assert places(impact) == [("run", ["web/src/user.ts:2"])]
    assert impact.not_followed == () and impact.not_read == ()
    assert "run now requires its second parameter" in text_of(repo)
    assert "{" not in text_of(repo) + json.dumps(impact_data(impact)["items"][0]["what"])  # type: ignore[index]


def test_a_changed_route_names_its_decorator(repo: Path, stage: Stage) -> None:
    route = '@router.post("/x")\ndef save({}): ...\n'
    stage({"api.py": route.format("a"), "user.py": "from api import save\nsave(1)\n"})
    git(repo, "commit", "-qm", "first")
    stage({"api.py": route.format("a, b")})

    assert "      also called by the framework (@router.post)\n" in text_of(repo)


# --- what is never read, or can't be -----------------------------------------


def test_what_could_not_be_read_is_never_a_removal(repo: Path, stage: Stage) -> None:
    stage({**PROJECT, "app/large.py": "def f(): ...\n", "app/user.py": "from app.large import f\n"})
    git(repo, "commit", "-qm", "first")
    stage({"app/large.py": "#" * 1_000_001, "app/service.py": "class Service(:\n"})
    stage_entry(repo, "120000", "app/b.py")

    impact = staged_impact(repo)

    assert impact.items == ()
    assert impact.not_read == ("app/b.py", "app/large.py", "app/service.py")
    assert impact.not_compared == ("app/b.py", "app/large.py", "app/service.py")
    text = render_impact(impact, show_all=False)
    assert text.startswith(NOT_COMPARED)
    assert (
        "Changed files RIP could not compare: app/b.py, app/large.py, app/service.py\n" in text
    )


def test_a_file_in_a_merge_conflict(repo: Path, stage: Stage) -> None:
    stage(PROJECT)
    commit_and_conflict(repo, "UU", "app/service.py", SERVICE)

    impact = staged_impact(repo)

    assert impact.items == ()
    assert impact.not_compared == ("app/service.py",)


def test_a_secret_file_is_never_asked_for(
    project: Path, stage: Stage, monkeypatch: pytest.MonkeyPatch
) -> None:
    secret = "id_rsa.py"
    stage({secret: "from app.service import Service\n", ".env": "A=1\n"})
    git(project, "commit", "-qm", "second")
    git(project, "rm", "-q", ".env")
    stage({"app/service.py": NEW_SERVICE})
    blobs = subprocess.run(
        ["git", "-C", str(project), "ls-files", "-s", secret], capture_output=True, check=True
    ).stdout.split()
    asked: list[bytes] = []
    run = subprocess.run

    def spy(command: list[str], **options: object) -> object:
        asked.append(" ".join(map(str, command)).encode() + (options.get("input") or b""))  # type: ignore[operator]
        return run(command, **options)  # type: ignore[call-overload]

    monkeypatch.setattr(subprocess, "run", spy)
    impact = staged_impact(project)

    assert impact.not_read == (secret,)
    assert len(impact.items) == 1
    assert not any(blobs[1] in call or b".env " in call for call in asked)


def test_the_time_limit_says_what_was_not_looked_at(project: Path, stage: Stage) -> None:
    stage({"app/service.py": NEW_SERVICE})

    impact = staged_impact(project, seconds=0)

    assert impact.missing == 4
    text = render_impact(impact, show_all=False)
    assert text.startswith(NOT_COMPARED)
    assert "Not looked at: 4 files for lack of time.\n" in text


def test_a_large_change_ends_soon_after_the_time_limit(repo: Path, stage: Stage) -> None:
    files = {f"app/m{n}.py": f"class C{n}:\n    def f{n}(self): ...\n" for n in range(60)}
    users = {f"app/u{n}.py": f"from app.m{n} import C{n}\nC{n}().f{n}()\n" for n in range(60)}
    for path, text in {**files, **users}.items():
        (repo / path).parent.mkdir(exist_ok=True)
        write(repo, path, text)
    git(repo, "add", ".")
    git(repo, "commit", "-qm", "first")
    for path in files:
        write(repo, path, files[path].split("\n")[0] + "\n    pass\n")
    git(repo, "add", ".")

    started = time.monotonic()
    assert staged_impact(repo, seconds=0).missing > 0
    assert time.monotonic() - started < 5


# --- the text -----------------------------------------------------------------


def place(path: str, line: int, **more: object) -> ImpactPlace:
    return ImpactPlace(path, line, "", more.pop("note", None), **more)  # type: ignore[arg-type]


def item(
    name: str,
    what: str,
    *found: ImpactPlace,
    path: str = "app/x.py",
    updated: int = 0,
    through: str | None = None,
    called_by: str | None = None,
) -> ImpactItem:
    return ImpactItem(path, name, what, found, 0, updated, through, called_by)


SAMPLE = Impact(
    items=(
        item(
            "ChatService(...)",
            'now requires "citation_checker"',
            place("backend/tests/api/test_workflows.py", 191),
            place("backend/tests/chat/test_service.py", 277),
            path="backend/app/chat/service.py",
            updated=1,
        ),
        item(
            "count_tokens",
            "was removed",
            place("backend/app/context_assembly/service.py", 19, is_import=True, more_uses=1),
            path="backend/app/core/tokens.py",
        ),
    ),
    others=tuple(item(f"f{n}", "changed inside") for n in range(15)),
    other_places=41,
    tests=("tests/a.py", "tests/b.py", "tests/c.py", "tests/d.py"),
    not_followed=(),
    partly_read=(),
    missing=0,
)


def test_the_output_is_that_of_the_design() -> None:
    assert render_impact(SAMPLE, show_all=False) == (
        "CHECK THESE: something changed and these places were not updated\n"
        "\n"
        '  ChatService(...) now requires "citation_checker"     backend/app/chat/service.py\n'
        "      backend/tests/api/test_workflows.py:191\n"
        "      backend/tests/chat/test_service.py:277\n"
        "      Also changed in this commit: 1 place\n"
        "\n"
        "  count_tokens was removed                             backend/app/core/tokens.py\n"
        "      backend/app/context_assembly/service.py:19       imports it; 1 more use in this file\n"
        "\n"
        "15 other definitions changed inside only; 41 places use them. --impact=all lists them.\n"
        "Test files that import the changed files: 4 (--impact=all lists them)\n"
        "This list may be incomplete: RIP cannot follow every call.\n"
    )


def test_the_output_when_there_is_nothing_to_check() -> None:
    impact = Impact((), (item("f", "changed inside"),), 1, (), (), (), 0)

    assert render_impact(impact, show_all=False) == (
        f"{CLEAN}\n"
        "1 definition changed inside only; 1 place uses it. --impact=all lists it.\n"
        "This list may be incomplete: RIP cannot follow every call.\n"
    )
    assert render_impact(NOTHING, show_all=False) == f"{CLEAN}\n{MAY_BE_INCOMPLETE}\n"


@pytest.mark.parametrize(
    "unsure",
    [
        {"partly_read": ("a.ts",)},
        {"not_followed": (NotFollowed("a.py", "b", 1),)},
    ],
)
def test_an_empty_list_claims_no_more_than_was_followed(unsure: dict[str, Any]) -> None:
    text = render_impact(replace(NOTHING, **unsure), show_all=False)

    assert text.startswith("Uses of the changed code: in the files RIP looked at, nothing")
    unused = Impact((), (item("f", "changed inside"),), 0, (), (), (), 0)
    assert "1 definition changed inside only. --impact=all" in render_impact(unused, show_all=False)


def test_all_lists_everything() -> None:
    impact = Impact(
        items=(item("f", "was removed", *(place("app/u.py", n) for n in range(1, 31))),),
        others=(item("g", "changed inside", place("app/v.py", 7), called_by="@tool"),),
        other_places=1,
        tests=("tests/a.py",),
        not_followed=(NotFollowed("app/n.py", 3, "from secret_plan import x"),),
        partly_read=("app/p.py",),
        missing=0,
        untracked=1,
        not_read=("app/r.py",),
    )

    text = render_impact(impact, show_all=True)

    assert all(f"      app/u.py:{n}\n" in text for n in range(1, 31))
    assert (
        "Changed inside only:\n\n"
        f"{'  g':<55}app/x.py\n"
        "      also called by the framework (@tool)\n"
        "      app/v.py:7\n"
    ) in text
    assert "Test files that import the changed files:\n  tests/a.py\n" in text
    assert "Files RIP could not read:\n  app/r.py\n" in text
    assert "Read only in part, or with an import RIP could not follow:\n  app/n.py:3\n  app/p.py\n" in text
    assert "Not looked at: 1 untracked file, 1 file RIP could not read.\n" in text
    assert "--impact=all" not in text
    assert "secret_plan" not in text  # the import as written is code
    assert text.endswith(f"{MAY_BE_INCOMPLETE}\n")


def test_a_method_that_did_not_follow_the_one_it_overrides() -> None:
    impact = Impact(
        items=(
            item(
                "Chroma.search",
                'now requires "limit"',
                ImpactPlace("app/chroma.py", 9, "Chroma.search", None),
                place("app/u.py", 4),
                path="app/chroma.py",
                through="VectorStore",
            ),
        ),
        others=(),
        other_places=0,
        tests=(),
        not_followed=(),
        partly_read=(),
        missing=0,
    )

    text = render_impact(impact, show_all=False)

    assert '  Chroma.search now requires "limit" (through VectorStore)  app/chroma.py\n' in text
    assert "app/chroma.py:9" in text and "the method itself, not changed\n" in text
    assert "app/u.py:4\n" in text


@pytest.mark.parametrize(
    ("what", "said"),
    [
        ('"a" is now called "b"', 'f: "a" is now called "b"'),
        ('"{1}" is now called "b"', 'f: its first parameter is now called "b"'),
        ('no longer takes "{11}"', "f no longer takes its parameter number 11"),
        ("takes its arguments in a different order", "f takes its arguments in a different order"),
    ],
)
def test_what_changed_reads_as_a_sentence(what: str, said: str) -> None:
    impact = Impact((item("f", what, place("app/u.py", 1)),), (), 0, (), (), (), 0)

    assert f"  {said}  " in render_impact(impact, show_all=False)


@pytest.mark.parametrize("count", [1, 2, 3, 7, 40])
@pytest.mark.parametrize("each", [1, 3, 9, 30])
def test_a_long_list_stays_within_20_lines_and_counts_the_rest(count: int, each: int) -> None:
    impact = Impact(
        items=tuple(
            item(
                f"f{n}",
                "was removed",
                *(place(f"app/u{n}.py", line) for line in range(1, each + 1)),
                updated=1,
                called_by="@tool",
            )
            for n in range(count)
        ),
        others=(item("g", "changed inside"),),
        other_places=3,
        tests=("tests/a.py",),
        not_followed=(NotFollowed("app/n.py", 3, "x"),),
        partly_read=(),
        missing=2,
        untracked=1,
        not_read=("app/q.py", "app/r.py"),
        not_compared=("app/r.py",),
        changed_aliases=("tsconfig.json",),
    )

    lines = render_impact(impact, show_all=False).splitlines()

    assert len(lines) <= 20
    shown = [line for line in lines if line.startswith("      app/u")]
    hidden = sum(
        int(line.split()[1]) for line in lines if line.startswith("      and ")
    )
    left = [line for line in lines if "changed definition" in line]
    if left:
        words = left[0].split()
        hidden += int(words[words.index("with") + 1])
        assert int(words[0]) + sum("was removed" in line for line in lines) == count
    assert shown and len(shown) + hidden == count * each
    assert max(
        sum(line.startswith(f"      app/u{n}.py:") for line in shown) for n in range(count)
    ) <= 8


def test_paths_and_names_are_escaped() -> None:
    bad = "app/\x1b[2K\u202e" + "sk-" + "a1B2" * 9 + ".py"
    impact = Impact(
        items=(item("f", "was removed", place(bad, 1), path=bad),),
        others=(item("g", "changed inside", place(bad, 1), path=bad),),
        other_places=1,
        tests=(bad,),
        not_followed=(NotFollowed(bad, 1, bad),),
        partly_read=(bad,),
        missing=0,
        not_read=(bad,),
        not_compared=("a.py",),
        changed_aliases=(bad,),
    )

    for text in (
        render_impact(impact, show_all=False),
        render_impact(impact, show_all=True),
    ):
        assert "\x1b" not in text and "\u202e" not in text and "a1B2a1B2" not in text
    assert "a1B2a1B2" not in json.dumps(impact_data(impact))


# --- the command ----------------------------------------------------------------


def test_the_command_adds_the_list_and_keeps_the_exit_code(
    project: Path, stage: Stage, capfd: pytest.CaptureFixture[str]
) -> None:
    stage({"app/service.py": NEW_SERVICE, "tests/test_d.py": "assert " + "True\n"})
    codes = [main(["review", "--staged", *extra]) for extra in ([], ["--block"])]
    capfd.readouterr()

    assert main(["review", "--staged", "--impact"]) == codes[0]
    out = capfd.readouterr().out
    assert out.index("rip review --staged") < out.index("CHECK THESE")
    assert out.endswith(f"{MAY_BE_INCOMPLETE}\n")
    assert "Service(store)" not in out  # no source line

    assert main(["review", "--staged", "--block", "--impact=all"]) == codes[1]
    assert "CHECK THESE" in capfd.readouterr().out


def test_json_holds_the_whole_list(
    project: Path, stage: Stage, capfd: pytest.CaptureFixture[str]
) -> None:
    stage({"app/service.py": NEW_SERVICE})

    assert main(["review", "--staged", "--impact", "--json"]) == 0

    document = json.loads(capfd.readouterr().out)
    assert document["impact_error"] is None
    assert document["impact"]["items"][0] == {
        "path": "app/service.py",
        "name": "Service(...)",
        "what": 'now requires "checker"',
        "places": [
            {
                "path": path,
                "line": 5,
                "inside": "go",
                "note": None,
                "path_hidden": False,
                "is_import": False,
                "more_uses": 0,
            }
            for path in ("app/a.py", "app/b.py", "tests/test_c.py")
        ],
        "more": 0,
        "already_updated": 0,
        "through": None,
        "called_by": None,
    }
    assert document["impact"]["may_be_incomplete"] == MAY_BE_INCOMPLETE
    assert "findings" in document


@pytest.mark.parametrize("extra", [[], ["--block"]])
def test_a_failure_is_named_and_changes_nothing_else(
    project: Path,
    stage: Stage,
    monkeypatch: pytest.MonkeyPatch,
    capfd: pytest.CaptureFixture[str],
    extra: list[str],
) -> None:
    def explode(*args: object, **options: object) -> None:
        raise GitError("text-that-must-not-print")

    stage({"app/service.py": NEW_SERVICE})
    monkeypatch.setattr("app.review.impact.staged_impact", explode)

    assert main(["review", "--staged", "--impact", *extra]) == 0
    captured = capfd.readouterr()
    assert captured.err == "rip: the impact list did not work (GitError)\n"
    assert "0 findings" in captured.out

    assert main(["review", "--staged", "--impact", "--json", *extra]) == 0
    document = json.loads(capfd.readouterr().out)
    assert document["impact"] is None
    assert document["impact_error"] == "the impact list did not work (GitError)"


def test_a_staged_secret_file_stops_the_list_before_anything_is_loaded(
    project: Path,
    stage: Stage,
    monkeypatch: pytest.MonkeyPatch,
    capfd: pytest.CaptureFixture[str],
) -> None:
    stage({"app/service.py": NEW_SERVICE, ".env": "A=1\n"})
    monkeypatch.setitem(sys.modules, "app.review.impact", None)

    assert main(["review", "--staged", "--impact"]) == 1
    captured = capfd.readouterr()
    assert captured.out.endswith(
        "\nImpact: not run: a staged secret file already blocks this commit.\n"
    )
    assert captured.err == ""

    assert main(["review", "--staged", "--impact", "--json"]) == 1
    document = json.loads(capfd.readouterr().out)
    assert document["impact"] is None
    assert document["impact_error"] == "not run: a staged secret file already blocks this commit"


@pytest.mark.parametrize(
    "argv",
    [
        ["--impact"],
        ["--impact", "--install-hook"],
        ["--impact", "--staged", "--install-hook"],
        ["--impact", "--staged", "--uninstall-hook"],
        ["--staged", "--impact=some"],
    ],
)
def test_misuse_is_a_usage_error(project: Path, argv: list[str]) -> None:
    with pytest.raises(SystemExit) as stop:
        main(["review", *argv])

    assert stop.value.code == 2
    assert not (project / ".git" / "hooks" / "pre-commit").exists()


def test_an_output_that_breaks_keeps_the_exit_code(
    project: Path, stage: Stage, monkeypatch: pytest.MonkeyPatch
) -> None:
    import app.cli

    stage({"app/service.py": NEW_SERVICE})
    write_text = app.cli._write

    def write_once(text: str) -> None:
        if "CHECK THESE" in text:
            raise OSError("closed")
        write_text(text)

    monkeypatch.setattr(app.cli, "_write", write_once)

    assert main(["review", "--staged", "--impact"]) == 0


def loaded(repo: Path, *args: str) -> set[str]:
    result = subprocess.run(
        [sys.executable, "-X", "importtime", "-m", "app.cli", "review", "--staged", *args],
        cwd=repo,
        env={**os.environ, "PYTHONPATH": str(BACKEND)},
        capture_output=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr[-500:]
    lines = result.stderr.decode("utf-8", "replace").splitlines()
    return {line.split("|")[-1].strip() for line in lines if "|" in line}


def test_only_the_flag_loads_the_impact_code(project: Path, stage: Stage) -> None:
    stage({"app/service.py": NEW_SERVICE})

    assert not [name for name in loaded(project) if name.startswith(("app.graph", "tree_sitter"))]
    assert "app.review.impact" not in loaded(project)

    modules = loaded(project, "--impact")
    assert {"app.review.impact", "app.graph.impact"} <= modules
    heavy = ("pydantic", "pathspec", "chromadb", "fastapi", "ollama", "tiktoken", "tree_sitter")
    assert not [name for name in modules if name.startswith(heavy)]


@pytest.mark.parametrize("extra", [[], ["--json"]])
def test_ctrl_c_stops_the_search(
    project: Path,
    stage: Stage,
    monkeypatch: pytest.MonkeyPatch,
    capfd: pytest.CaptureFixture[str],
    extra: list[str],
) -> None:
    def interrupt(*args: object, **options: object) -> None:
        raise KeyboardInterrupt

    stage({"app/service.py": NEW_SERVICE})
    monkeypatch.setattr("app.review.impact.staged_impact", interrupt)

    assert main(["review", "--staged", "--impact", *extra]) == 130
    assert capfd.readouterr().err == "Stopped.\n"


# --- never an all-clear for what was not looked at ------------------------------


def shown(capfd: pytest.CaptureFixture[str], *args: str) -> str:
    """What the command prints below the report."""

    assert main(["review", "--staged", args[0] if args else "--impact"]) == 0
    return capfd.readouterr().out.partition("`rip review --help`.\n\n")[2]


def test_an_importer_that_does_not_parse_is_not_read(
    project: Path, stage: Stage, capfd: pytest.CaptureFixture[str]
) -> None:
    stage({"app/b.py": CALLER + "def (:\n", "app/a.py": "", "tests/test_c.py": ""})
    git(project, "commit", "-qm", "second")
    stage({"app/service.py": "x = 1\n"})

    out = shown(capfd)
    assert out.startswith("Uses of the changed code: in the files RIP looked at, nothing")
    assert "Not looked at: 1 file RIP could not read (app/b.py).\n" in out
    assert "could not follow" not in out
    assert "Files RIP could not read:\n  app/b.py\n" in shown(capfd, "--impact=all")

    assert main(["review", "--staged", "--impact", "--json"]) == 0
    data = json.loads(capfd.readouterr().out)["impact"]
    assert (data["not_read"], data["not_followed"]) == (["app/b.py"], [])


def test_an_old_version_that_does_not_parse_is_no_import(
    repo: Path, stage: Stage, monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture[str]
) -> None:
    stage({"a.py": "def (:\n", "b.py": "x = 1\n"})
    git(repo, "commit", "-qm", "first")
    monkeypatch.chdir(repo)
    stage({"a.py": "x = 1\n", "b.py": "x = 2\n"})

    out = shown(capfd)
    assert "Changed files RIP could not compare: a.py\n" in out
    assert "could not follow" not in out
    assert out.startswith("Uses of the changed code: in the files RIP looked at")


def test_an_untracked_file_qualifies_the_all_clear(
    project: Path, stage: Stage, capfd: pytest.CaptureFixture[str]
) -> None:
    stage({"app/service.py": SERVICE + "\nX = 1\n"})
    assert shown(capfd).startswith(CLEAN)

    write(project, "new.py", "x\n")
    assert shown(capfd).startswith("Uses of the changed code: in the files RIP looked at")


def test_files_that_could_not_be_read_are_named(
    project: Path, stage: Stage, capfd: pytest.CaptureFixture[str]
) -> None:
    stage({f"bad{n}.py": "def (:\n" for n in range(5)})
    git(project, "commit", "-qm", "second")
    stage({"app/service.py": NEW_SERVICE})

    out = shown(capfd)
    assert (
        "Not looked at: 5 files RIP could not read "
        "(bad0.py, bad1.py, bad2.py and 2 more; --impact=all lists them).\n"
    ) in out
    assert len(out.splitlines()) <= 20


@pytest.mark.parametrize("name", ["tsconfig.json", "web/tsconfig.app.json", "package.json"])
def test_only_a_configuration_file_is_no_all_clear(
    project: Path, stage: Stage, capfd: pytest.CaptureFixture[str], name: str
) -> None:
    stage({name: "{}"})

    for flag in ("--impact", "--impact=all"):
        assert shown(capfd, flag) == (
            f"{NO_SOURCE}Not checked: whether a change to import aliases broke an import ({name})\n"
        )

    assert main(["review", "--staged", "--impact", "--json"]) == 0
    data = json.loads(capfd.readouterr().out)["impact"]
    assert (data["not_looked_for"], data["changed_aliases"]) == (
        "no Python, TypeScript or JavaScript file is staged",
        [name],
    )


def test_without_a_source_file_it_says_so(
    project: Path, stage: Stage, capfd: pytest.CaptureFixture[str]
) -> None:
    stage({"notes.md": "x\n"})

    assert shown(capfd) == NO_SOURCE


def test_a_configuration_file_beside_source_files(
    project: Path, stage: Stage, capfd: pytest.CaptureFixture[str]
) -> None:
    stage({"tsconfig.json": "{}"})
    git(project, "commit", "-qm", "second")
    git(project, "rm", "-q", "tsconfig.json")
    stage({"app/service.py": NEW_SERVICE})

    out = shown(capfd)
    assert out.startswith("CHECK THESE")
    assert "Not checked: whether a change to import aliases broke an import (tsconfig.json)\n" in out


def test_a_caller_that_only_got_other_line_ends(
    project: Path, stage: Stage, capfd: pytest.CaptureFixture[str]
) -> None:
    git(project, "config", "core.autocrlf", "false")
    stage({"app/service.py": NEW_SERVICE})
    (project / "app/a.py").write_bytes(CALLER.replace("\n", "\r\n").encode())
    git(project, "add", "app/a.py")

    assert "      Also changed in this commit: 1 place\n" in shown(capfd)


ALIASES = "Not checked: whether a change to import aliases broke an import"


def test_all_names_every_file_of_the_notes(
    project: Path, stage: Stage, capfd: pytest.CaptureFixture[str]
) -> None:
    folders = [f"p{n}" for n in range(5)]
    stage({f"{folder}/a.py": "x = 1\n" for folder in folders})
    git(project, "commit", "-qm", "second")
    stage({f"{folder}/a.py": "def (:\n" for folder in folders})
    stage({f"{folder}/tsconfig.json": "{}" for folder in folders})

    out = shown(capfd)
    names = "p0/{0}, p1/{0}, p2/{0} and 2 more"
    pointer = "--impact=all lists them)\n"
    assert f"could not compare: {names.format('a.py')} ({pointer}" in out
    assert f"{ALIASES} ({names.format('tsconfig.json')}; {pointer}" in out

    out = shown(capfd, "--impact=all")
    everything = ", ".join(f"{folder}/tsconfig.json" for folder in folders)
    assert f"{ALIASES} ({everything})\n" in out
    assert "more" not in out


PACKAGE = '{"name": "a", "version": "1", "imports": {"#x": "./x.js"}, "dependencies": {}}'
TSCONFIG = '{"compilerOptions": {"strict": true, "paths": {"@/*": ["./*"]}}, "include": ["src"]}'


@pytest.mark.parametrize(
    ("name", "old", "new", "is_named"),
    [
        ("package.json", PACKAGE, PACKAGE.replace('"1"', '"2"'), False),
        ("package.json", PACKAGE, PACKAGE.replace("{}", '{"b": "1"}'), False),
        ("package.json", PACKAGE, PACKAGE.replace('"a"', '"b"'), True),
        ("package.json", PACKAGE, PACKAGE.replace("./x.js", "./y.js"), True),
        ("package.json", PACKAGE, "{", True),
        ("package.json", "{", PACKAGE, True),
        ("package.json", PACKAGE, "[]", True),
        ("tsconfig.json", TSCONFIG, "// why\n" + TSCONFIG.replace("true", "false"), False),
        ("tsconfig.json", TSCONFIG, TSCONFIG.replace("./*", "./lib/*"), True),
        ("tsconfig.json", TSCONFIG, TSCONFIG.replace('["src"]', '["lib"]'), True),
        ("tsconfig.json", TSCONFIG, '{"extends": "./b.json"}', True),
        pytest.param("tsconfig.json", TSCONFIG, "#" * 1_000_001, True, id="too large"),
        ("package.json", PACKAGE, None, True),
    ],
)
def test_only_a_change_that_can_move_an_import_gives_the_note(
    project: Path,
    stage: Stage,
    capfd: pytest.CaptureFixture[str],
    name: str,
    old: str,
    new: str | None,
    is_named: bool,
) -> None:
    stage({name: old})
    git(project, "commit", "-qm", "second")
    if new is None:
        git(project, "rm", "-q", name)
    else:
        stage({name: new})

    assert (ALIASES in shown(capfd)) is is_named


def test_without_the_typescript_parser_python_is_still_compared(
    project: Path, stage: Stage, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    web = {"web/a.ts": "export function run() {}\n", "web/gone.ts": "export const b = 1\n"}
    stage(web)
    git(project, "commit", "-qm", "web")
    git(project, "rm", "-q", "web/gone.ts")
    stage({"app/service.py": NEW_SERVICE, "web/a.ts": "export const other = 1\n"})
    # What Python does when a package is not installed.
    monkeypatch.setitem(sys.modules, "tree_sitter_typescript", None)

    main(["review", "--staged", "--impact=all"])
    out, err = capsys.readouterr()

    assert "did not work" not in err
    assert 'Service(...) now requires "checker"' in out
    assert "was removed" not in out
    assert "web/a.ts" in out and "web/gone.ts" in out

    impact = staged_impact(project)
    assert impact.not_read == ("web/a.ts", "web/gone.ts")
    assert impact.not_compared == ("web/a.ts", "web/gone.ts")
