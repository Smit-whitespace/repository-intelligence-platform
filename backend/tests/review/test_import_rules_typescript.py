"""RIP-B1 to B3 for TypeScript and JavaScript, in real git repositories."""

import json
import os
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from app.cli import main
from app.review import source_files
from app.review.git import list_staged
from app.review.import_rules import check_import_rules
from app.review.report import NotRun, ReviewReport, render_json, render_text
from tests.review.conftest import CONFLICTS, commit_and_conflict, git, stage_entry
from tests.review.test_import_rules import (
    BACKEND,
    FORBIDDEN,
    PROJECT,
    RULES,
    commit,
    places,
    review,
    rule,
    rule_findings,
)

Stage = Callable[[dict[str, str]], None]

RULE = rule(
    "UI stands alone",
    files=("web/ui/**",),
    cannot_import=("web/features/chat.ts",),
    reason="ADR-0024",
)
ALIASES = '{"compilerOptions": {"paths": {"@/*": ["./*"]}}}'
WEB = {
    RULES: RULE,
    "web/tsconfig.json": ALIASES,
    "web/ui/Button.tsx": "export const Button = 1;\n",
    "web/features/chat.ts": "export const send = 1;\nexport type Chat = string;\nexport default 1;\n",
    "web/features/index.ts": 'export { send } from "./chat";\n',
    "web/lib/x.ts": "export const x = 1;\n",
}
BAD = 'import { send } from "@/features/chat";\n'
PARTLY_READ = 'const a = f<typeof import("../lib/x")>();\n'
NO_PARSER = NotRun("import rules for TypeScript", "the parser could not load")
HEAVY = ("pydantic", "pathspec", "chromadb", "fastapi", "ollama", "tiktoken")


@pytest.fixture
def web(repo: Path, stage: Stage) -> Path:
    stage(WEB)
    commit(repo)
    return repo


@pytest.fixture
def no_parser(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(sys.modules, "tree_sitter", None)


def not_followed(report: ReviewReport) -> list[tuple[str, int, str]]:
    return [(item.path, item.line, item.what) for item in report.not_followed]


# --- what counts as an import --------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "line"),
    [
        ('import { send } from "../features/chat";\n', 1),
        ('import chat from "../features/chat.js";\n', 1),
        ('import * as chat from "@/features/chat";\n', 1),
        ('import "@/features/chat";\n', 1),
        ('import type { Chat } from "@/features/chat";\n', 1),
        ('import { type Chat } from "@/features/chat";\n', 1),
        ('const chat = require("../features/chat");\n', 1),
        ('function f() {\n  return import("../features/chat");\n}\n', 2),
        ('export { send } from "../features/chat";\n', 1),
        ('export * from "../features/chat";\n', 1),
        ('import {\n  other,\n  send,\n} from "@/features/chat";\n', 3),
        ('import { send } from "@/features";\n', 1),
    ],
)
def test_every_form_of_import_counts(web: Path, stage: Stage, text: str, line: int) -> None:
    stage({"web/ui/Button.tsx": text})

    # The names of one statement can stand on several lines.
    assert places(review(web))[-1] == ("RIP-B1", "web/ui/Button.tsx", line, "added")


@pytest.mark.parametrize(
    "ending", [".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs", ".mts", ".cts", ".TSX"]
)
def test_every_ending_is_judged(web: Path, stage: Stage, ending: str) -> None:
    stage({f"web/ui/new{ending}": BAD})

    assert places(review(web)) == [("RIP-B1", f"web/ui/new{ending}", 1, "added")]


def test_the_message_names_the_defining_file(web: Path, stage: Stage) -> None:
    stage({"web/ui/Button.tsx": 'import { send } from "@/features";\n'})

    assert [item.message for item in rule_findings(review(web))] == [
        'web/features/chat.ts is not allowed here by your rule "UI stands alone" (ADR-0024)'
    ]


def test_an_allowed_import_a_package_and_a_stylesheet_are_silent(
    web: Path, stage: Stage
) -> None:
    stage(
        {
            "web/ui/app.css": "",
            "web/ui/Button.tsx": 'import { x } from "@/lib/x";\nimport React from "react";\n'
            'import "./app.css";\n',
        }
    )

    report = review(web)

    assert report.findings == () and report.not_followed == () and report.exit_code == 0


def test_both_languages_in_one_commit(repo: Path, stage: Stage) -> None:
    stage(PROJECT | WEB | {RULES: rule() + RULE})
    commit(repo)

    stage({"chat/service.py": FORBIDDEN, "web/ui/Button.tsx": BAD})

    assert places(review(repo)) == [
        ("RIP-B1", "chat/service.py", 1, "added"),
        ("RIP-B1", "web/ui/Button.tsx", 1, "added"),
    ]
    assert review(repo, block=True).exit_code == 1


# --- only what this commit broke ---------------------------------------------------------


def test_a_reformatted_import_is_silent_and_another_name_is_not(
    web: Path, stage: Stage
) -> None:
    stage({"web/ui/Button.tsx": BAD})
    commit(web)

    stage({"web/ui/Button.tsx": f'const a = 1;\n{BAD.replace("@/", "../")}'})
    assert places(review(web)) == []

    stage({"web/ui/Button.tsx": BAD + BAD.replace("send", "other")})
    assert places(review(web)) == [("RIP-B1", "web/ui/Button.tsx", 2, "added")]


def test_a_file_moved_into_a_forbidden_folder_is_reported(web: Path, stage: Stage) -> None:
    stage({"web/lib/panel.tsx": BAD + "export const a = 1;\nexport const b = 2;\n"})
    commit(web)

    git(web, "mv", "web/lib/panel.tsx", "web/ui/panel.tsx")

    assert places(review(web)) == [("RIP-B1", "web/ui/panel.tsx", 1, "current")]


def test_a_note_accepts_the_import(web: Path, stage: Stage) -> None:
    note = "// rip: " + "accepted RIP-B1 — moved out next week\n"
    stage({"web/ui/Button.tsx": note + BAD})

    assert review(web, block=True).exit_code == 1
    assert review(web, block=True, accept=True).exit_code == 0


def test_a_loosened_and_a_dead_rule_are_reported(web: Path, stage: Stage) -> None:
    stage({RULES: RULE.replace("chat.ts", "gone.ts")})

    assert [item[0] for item in places(review(web))] == ["RIP-B2", "RIP-B3"]


# --- aliases -------------------------------------------------------------------------------


def test_each_version_is_judged_with_its_own_aliases(web: Path, stage: Stage) -> None:
    stage({"web/ui/Button.tsx": BAD})
    commit(web)

    stage(
        {
            "web/tsconfig.json": ALIASES.replace("@/", "~/"),
            "web/ui/Button.tsx": BAD.replace("@/", "~/"),
        }
    )
    # Not staged, so it must not count.
    (web / "web/tsconfig.json").write_text("{}", encoding="utf-8")

    report = review(web)

    assert places(report) == [] and not_followed(report) == []

    stage({"web/ui/New.tsx": BAD.replace("@/", "~/"), "web/tsconfig.json": "{}"})
    assert places(review(web)) == []

    stage({"web/tsconfig.json": ALIASES.replace("@/", "~/")})
    assert places(review(web)) == [("RIP-B1", "web/ui/New.tsx", 1, "added")]


def test_a_changed_tsconfig_alone_judges_no_other_file(web: Path, stage: Stage) -> None:
    """A documented limit; ``rip boundaries`` sees the import."""

    stage({"web/ui/Button.tsx": BAD.replace("@/", "~/")})
    commit(web)

    stage({"web/tsconfig.json": ALIASES.replace("@/", "~/")})

    assert places(review(web)) == []


def test_a_configuration_of_any_name_is_read(web: Path, stage: Stage) -> None:
    stage(
        {
            "web/tsconfig.json": '{"extends": "./config/shared.json"}',
            "web/config/shared.json": ALIASES.replace("./*", "../*"),
        }
    )
    commit(web)

    stage({"web/ui/Button.tsx": BAD})

    assert places(review(web)) == [("RIP-B1", "web/ui/Button.tsx", 1, "added")]


def test_what_could_not_be_followed_is_listed_and_changes_nothing(
    web: Path, stage: Stage
) -> None:
    stage(
        {
            "web/tsconfig.json": '{\n"extends": "@tsconfig/node20",' + ALIASES[1:],
            "web/ui/Button.tsx": 'import a from "./gone";\nimport b from "@/gone";\n',
        }
    )

    report = review(web, block=True)

    assert not_followed(report) == [
        ("web/tsconfig.json", 2, 'extends "@tsconfig/node20", which is a package'),
        ("web/ui/Button.tsx", 1, '"./gone"'),
        ("web/ui/Button.tsx", 2, '"@/gone"'),
    ]
    assert report.exit_code == 0


def test_alias_problems_are_not_listed_for_a_python_change(repo: Path, stage: Stage) -> None:
    stage(PROJECT | WEB | {RULES: rule() + RULE, "web/tsconfig.json": "{"})
    commit(repo)

    stage({"chat/service.py": "x = 2\n"})

    assert review(repo).not_followed == ()


# --- what cannot be read ---------------------------------------------------------------------


@pytest.mark.parametrize(
    ("path", "text", "bad_line"),
    [
        ("web/ui/Button.tsx", PARTLY_READ + BAD, 2),
        # Too deep for the walk that finds uses of modules; the imports are found.
        ("web/ui/deep.py", "import web.features.chat\nx = a" + ".b()" * 400 + "\n", 1),
    ],
    ids=["typescript", "python"],
)
def test_a_partly_read_file_is_judged_and_named(
    web: Path, stage: Stage, path: str, text: str, bad_line: int
) -> None:
    stage({"web/features/chat.py": ""})
    stage({RULES: RULE.replace("chat.ts", "chat.*")})
    commit(web)

    stage({path: text})

    report = review(web)

    assert places(report) == [("RIP-B1", path, bad_line, "added")]
    assert not_followed(report) == [(path, 0, "read only in part, so an import may be missing")]
    assert report.not_run == ()


def test_a_partly_read_target_is_named(web: Path, stage: Stage) -> None:
    """The name could have come from the part that was skipped."""

    stage({"web/lib/index.ts": 'export * from "./part";\n', "web/lib/part.ts": PARTLY_READ})
    commit(web)

    stage({"web/ui/Button.tsx": 'import { send } from "@/lib";\n'})

    assert not_followed(review(web)) == [
        ("web/lib/part.ts", 0, "read only in part, so an import may be missing")
    ]


def test_a_staged_file_rip_does_not_read_is_named(web: Path, stage: Stage) -> None:
    stage_entry(web, "120000", "web/ui/link.ts", "Button.tsx")
    stage({"web/ui/binary.js": "a\0b"})

    assert not_followed(review(web)) == [
        ("web/ui/binary.js", 0, "not text"),
        ("web/ui/link.ts", 0, "a link"),
    ]


@pytest.mark.parametrize("kind", CONFLICTS)
@pytest.mark.parametrize("path", ["web/ui/Button.tsx", "web/tsconfig.json"])
def test_a_file_in_a_conflict_does_not_hide_the_others(
    repo: Path, stage: Stage, kind: str, path: str
) -> None:
    stage(WEB)
    commit_and_conflict(repo, kind, path, WEB[path])
    stage({"web/ui/other.ts": BAD.replace("@/", "../")})

    report = review(repo, block=True)

    assert report.not_run == ()
    assert places(report) == [("RIP-B1", "web/ui/other.ts", 1, "added")]
    assert path in [item.path for item in report.not_followed]


# --- the parser --------------------------------------------------------------------------------


@pytest.mark.usefixtures("no_parser")
def test_without_the_parser_python_is_still_judged(repo: Path, stage: Stage) -> None:
    stage(PROJECT | WEB | {RULES: rule() + RULE})
    commit(repo)
    stage({"chat/service.py": FORBIDDEN, "web/ui/Button.tsx": BAD, "web/ui/New.ts": BAD})

    report = review(repo)

    assert places(report) == [("RIP-B1", "chat/service.py", 1, "added")]
    # Button.tsx lost its old content, so RIP-G1 had to read it too.
    names = NotRun("removed names in TypeScript", NO_PARSER.reason)
    assert report.not_run == (NO_PARSER, names)
    assert report.exit_code == 2
    assert (
        "Did not run: import rules for TypeScript (the parser could not load)"
        in render_text(report)
    )
    assert json.loads(render_json(report))["not_run"] == [
        {"check": item.check, "reason": item.reason} for item in (NO_PARSER, names)
    ]
    assert review(repo, block=True).exit_code == 1


@pytest.mark.usefixtures("no_parser")
def test_without_the_parser_a_secret_file_still_blocks(web: Path, stage: Stage) -> None:
    stage({".env": "A=1\n", "web/ui/Button.tsx": BAD})

    report = review(web)

    assert [item.finding.check_id for item in report.findings] == ["RIP-S3"]
    assert report.exit_code == 1


@pytest.mark.usefixtures("no_parser")
def test_a_python_commit_needs_no_parser(repo: Path, stage: Stage) -> None:
    stage(PROJECT | WEB | {RULES: rule() + RULE})
    commit(repo)
    stage({"chat/service.py": FORBIDDEN, "web/tsconfig.json": "{}"})

    report = review(repo)

    assert places(report) == [("RIP-B1", "chat/service.py", 1, "added")]
    assert report.not_run == ()


def _command(repo: Path, *options: str, first_on_path: Path = BACKEND) -> Any:
    return subprocess.run(
        [sys.executable, *options, "-m", "app.cli", "review", "--staged"],
        cwd=repo,
        env={**os.environ, "PYTHONPATH": os.pathsep.join([str(first_on_path), str(BACKEND)])},
        capture_output=True,
        check=False,
    )


def test_a_parser_that_ends_the_process_cannot_hide_a_secret_file(
    web: Path, stage: Stage, tmp_path: Path
) -> None:
    fake = tmp_path / "fake"
    fake.mkdir()
    (fake / "tree_sitter.py").write_text("import os\nos._exit(3)\n", encoding="utf-8")
    stage({"web/ui/Button.tsx": BAD})

    # The parser really does end it.
    assert _command(web, first_on_path=fake).returncode == 3

    stage({".env": "A=1\n"})
    result = _command(web, first_on_path=fake)

    assert result.returncode == 1
    assert b"RIP-S3  .env" in result.stdout


@pytest.mark.parametrize("language", ["typescript", "python"])
def test_the_real_command_loads_the_parser_only_for_typescript(
    repo: Path, stage: Stage, language: str
) -> None:
    stage(PROJECT | WEB | {RULES: rule() + RULE})
    commit(repo)
    stage({"web/ui/Button.tsx": BAD} if language == "typescript" else {"chat/service.py": FORBIDDEN})

    result = _command(repo, "-X", "importtime")

    assert b"RIP-B1" in result.stdout
    loaded = {
        line.split("|")[-1].strip()
        for line in result.stderr.decode("utf-8", "replace").splitlines()
        if "|" in line
    }
    assert ("tree_sitter" in loaded) == (language == "typescript")
    assert [name for name in loaded if name.startswith(HEAVY)] == []


# --- git rounds ----------------------------------------------------------------------------------


def _rounds(repo: Path, monkeypatch: pytest.MonkeyPatch) -> list[set[str]]:
    calls: list[set[str]] = []
    real = source_files.read_blobs

    def counted(repo: Path, wanted: dict[str, str], *more: Any) -> Any:
        calls.append(set(wanted))
        return real(repo, wanted, *more)

    monkeypatch.setattr(source_files, "read_blobs", counted)
    check_import_rules(repo, list_staged(repo), [])
    return calls


def test_the_configurations_are_read_with_the_changed_files(
    web: Path, stage: Stage, monkeypatch: pytest.MonkeyPatch
) -> None:
    configurations = {
        "package.json", "web/package.json", "web/tsconfig.json", "web/tsconfig.app.json",
        "api/jsconfig.json",
    }  # fmt: skip
    stage({path: "{}" for path in configurations - {"web/tsconfig.json"}})
    stage({"web/node_modules/a/package.json": "{}", "web/node_modules/a/tsconfig.app.json": "{}"})
    commit(web)
    stage({"web/ui/Button.tsx": BAD})

    rounds = _rounds(web, monkeypatch)

    changed = {RULES, "web/ui/Button.tsx"} | configurations
    # The index, HEAD, and the file the import leads to.
    assert rounds == [changed, changed, {"web/features/chat.ts"}]


def test_a_python_change_reads_no_configuration(
    repo: Path, stage: Stage, monkeypatch: pytest.MonkeyPatch
) -> None:
    stage(PROJECT | WEB | {RULES: rule() + RULE})
    commit(repo)
    stage({"chat/service.py": "x = 2\n"})

    assert _rounds(repo, monkeypatch) == [{RULES, "chat/service.py"}] * 2


# --- rip boundaries --------------------------------------------------------------------------------


@pytest.fixture
def boundaries(
    repo: Path, monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture[str]
) -> Callable[[], tuple[int, str]]:
    monkeypatch.chdir(repo)

    def run() -> tuple[int, str]:
        code = main(["boundaries"])
        return code, capfd.readouterr().out.replace("\r\n", "\n")

    return run


Boundaries = Callable[[], tuple[int, str]]


def test_boundaries_counts_files_of_both_languages(stage: Stage, boundaries: Boundaries) -> None:
    stage(WEB | {"web/ui/tool.py": "", "web/ui/OLD.JS": "", "web/ui/app.css": ""})

    assert boundaries() == (
        0, "1 rule, 0 broken.\n  UI stands alone  checked 3 files\n",
    )


def test_boundaries_sees_an_import_that_only_the_tsconfig_changed(
    web: Path, stage: Stage, boundaries: Boundaries
) -> None:
    stage({"web/ui/Button.tsx": BAD.replace("@/", "~/")})
    commit(web)
    assert boundaries()[0] == 0

    stage({"web/tsconfig.json": ALIASES.replace("@/", "~/")})

    code, out = boundaries()
    assert code == 1
    assert "RIP-B1  web/ui/Button.tsx:1  web/features/chat.ts is not allowed" in out


def test_boundaries_names_what_it_read_in_part_and_the_problems_of_a_tsconfig(
    stage: Stage, boundaries: Boundaries
) -> None:
    stage(
        WEB
        | {
            "web/tsconfig.json": '{"extends": "@tsconfig/node20",' + ALIASES[1:],
            "web/ui/Button.tsx": PARTLY_READ + 'import a from "./gone";\n',
        }
    )

    assert boundaries() == (
        0,
        "1 rule, 0 broken.\n"
        "  UI stands alone  checked 1 file\n"
        "1 file was read only in part, so an import may be missing:\n"
        "  web/ui/Button.tsx\n"
        "1 import could not be followed:\n"
        '  web/ui/Button.tsx:2  "./gone"\n'
        "1 problem in the TypeScript configuration:\n"
        '  web/tsconfig.json:1  extends "@tsconfig/node20", which is a package\n',
    )


def test_boundaries_does_not_pass_a_typescript_file_it_may_not_read(
    repo: Path, stage: Stage, boundaries: Boundaries
) -> None:
    stage(WEB)
    stage_entry(repo, "120000", "web/ui/link.ts", "Button.tsx")

    code, out = boundaries()

    assert code == 2
    assert "checked 1 file\n1 file could not be read:\n  web/ui/link.ts  a link\n" in out


@pytest.mark.usefixtures("no_parser")
def test_boundaries_without_the_parser_is_not_a_pass(
    stage: Stage, boundaries: Boundaries
) -> None:
    stage(PROJECT | WEB | {RULES: rule() + RULE})

    assert boundaries() == (
        2,
        "2 rules, 0 broken.\n"
        "  Chat never indexes  checked 2 files\n"
        "  UI stands alone     checked no Python, TypeScript or JavaScript file\n"
        "Did not run: import rules for TypeScript (the parser could not load)\n",
    )

    stage({"chat/service.py": FORBIDDEN})
    code, out = boundaries()
    assert code == 1
    assert "RIP-B1  chat/service.py:1" in out and "Did not run" in out
