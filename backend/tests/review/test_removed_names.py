"""RIP-G1 in ``rip review --staged``: a commit removes what another file imports."""

import itertools
import json
import os
import subprocess
import sys
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from app.graph.impact import ChangedFile, find_impact
from app.graph.snapshot import Readings
from app.review import git as review_git
from app.review import removed_names
from app.review.git import grep_index, list_staged
from app.review.index_files import list_tracked, read_blobs
from app.review.report import NotRun, ReviewReport, render_json, render_text
from tests.review.conftest import git, stage_entry
from tests.review.test_import_rules import RULES, commit, review, rule

Stage = Callable[[dict[str, str]], None]
Edit = Callable[[dict[str, str | None]], ReviewReport]

BACKEND = Path(__file__).resolve().parents[2]
HEAVY = ("pydantic", "pathspec", "chromadb", "fastapi", "ollama", "tiktoken")

TOKENS = "app/tokens.py"
SERVICE = "app/service.py"
PYTHON = {
    "app/__init__.py": "",
    TOKENS: "import json\n\n\ndef count(text):\n    return len(text)\n\n\ndef keep():\n    return 2\n",
    SERVICE: "import os\n\nfrom app.tokens import count\n\nprint(count('x'), os.sep)\n",
}
KEPT = "def keep():\n    return 2\n"

LIB = "web/lib/tokens.ts"
PANEL = "web/ui/Panel.tsx"
TYPESCRIPT = {
    "web/tsconfig.json": '{"compilerOptions": {"paths": {"@/*": ["./*"]}}}',
    LIB: "export function count(text: string) {\n  return text.length;\n}\nexport const keep = 2;\n",
    PANEL: 'import { count } from "@/lib/tokens";\n\nexport const size = count("x");\n',
}
TS_KEPT = "export const keep = 2;\n"


@pytest.fixture
def edit(repo: Path, stage: Stage) -> Edit:
    """Stage changes on top of what was staged before; None deletes a file."""

    def _edit(files: dict[str, str | None]) -> ReviewReport:
        commit(repo)
        for path, text in files.items():
            if text is None:
                git(repo, "rm", "-q", path)
        stage({path: text for path, text in files.items() if text is not None})
        return review(repo)

    return _edit


def found(report: ReviewReport) -> list[tuple[str, int | None, str]]:
    assert report.not_run == ()
    return [
        (item.finding.path, item.finding.line, item.finding.message)
        for item in report.findings
        if item.finding.check_id == "RIP-G1"
    ]


def uses(names: str, path: str) -> str:
    return f"uses {names}, which this commit removes from {path}"


def impact_files(repo: Path) -> set[str]:
    """The files in which ``--impact`` shows a place that imports what was removed."""

    staged = list_staged(repo)
    index = read_blobs(repo, list_tracked(repo, "index").blobs)
    head = read_blobs(repo, list_tracked(repo, "HEAD").blobs)
    changed = [
        ChangedFile(
            None if item.status[0] in "AC" else item.old_path or item.path,
            None if item.status[0] == "D" else item.path,
            frozenset(),
        )
        for item in staged
    ]
    old_paths = {file.old_path for file in changed}
    impact = find_impact(
        {path: text for path, text in head.texts.items() if path in old_paths},
        index.texts,
        changed,
        {},
        Readings(),
    )
    return {
        place.path
        for item in impact.items
        if item.what == "was removed"
        for place in item.places
    }


# --- removed and still imported --------------------------------------------------------


def test_a_removed_function_that_is_still_imported(stage: Stage, edit: Edit) -> None:
    stage(PYTHON)

    report = edit({TOKENS: KEPT})

    assert found(report) == [(SERVICE, 3, uses("count", TOKENS))]
    finding = next(i.finding for i in report.findings if i.finding.check_id == "RIP-G1")
    assert finding.side == "current"
    assert finding.informational and not finding.can_accept
    assert report.exit_code == 0


def test_a_removed_typescript_function_that_is_still_imported(stage: Stage, edit: Edit) -> None:
    stage(TYPESCRIPT)

    assert found(edit({LIB: TS_KEPT})) == [(PANEL, 1, uses("count", LIB))]


def test_block_does_not_block_on_it(repo: Path, stage: Stage, edit: Edit) -> None:
    stage(PYTHON)
    edit({TOKENS: KEPT})

    report = review(repo, block=True)

    assert len(found(report)) == 1
    assert report.exit_code == 0


@pytest.mark.parametrize(
    ("old", "new", "name"),
    [
        ("count = 1\n", "other = 1\n", "count"),
        ("count: int = 1\n", "", "count"),
        ("count, other = 1, 2\n", "other = 2\n", "count"),
        ("(count, other) = 1, 2\n", "other = 2\n", "count"),
        ("type count = int\n", "", "count"),
        ("class count:\n    def a(self): ...\n", "class total:\n    def a(self): ...\n", "count"),
        ("async def count(): ...\n", "async def total(): ...\n", "count"),
        ("@cache\ndef count(): ...\n", "", "count"),
    ],
)
def test_every_kind_of_python_definition(
    stage: Stage, edit: Edit, old: str, new: str, name: str
) -> None:
    stage(PYTHON | {TOKENS: old})

    assert found(edit({TOKENS: new})) == [(SERVICE, 3, uses(name, TOKENS))]


@pytest.mark.parametrize(
    "old",
    [
        "export const count = 1;\n",
        "export let count = 1;\n",
        "export async function count() {}\n",
        "export abstract class count {}\n",
        "export type count = string;\n",
        "export interface count {}\n",
        "export enum count { a }\n",
        "const count = 1;\nexport { count };\n",
        "const a = 1;\nexport {\n  a as count,\n};\n",
    ],
)
def test_every_kind_of_typescript_definition(stage: Stage, edit: Edit, old: str) -> None:
    stage(TYPESCRIPT | {LIB: old})

    [(path, line, _)] = found(edit({LIB: "export const other = 1;\n"}))

    assert (path, line) == (PANEL, 1)


def test_a_removed_default_export(stage: Stage, edit: Edit) -> None:
    stage(
        TYPESCRIPT
        | {
            LIB: "export default function count() {}\n",
            PANEL: 'import total from "../lib/tokens";\n',
        }
    )

    assert found(edit({LIB: "export function count() {}\n"})) == [(PANEL, 1, uses("count", LIB))]


@pytest.mark.parametrize("text", ['"."', '"./index"', '"../panels"'])
def test_a_removed_default_export_of_an_index_file(stage: Stage, edit: Edit, text: str) -> None:
    index = "web/panels/index.ts"
    stage({index: "export default class Go {}\n", "web/panels/a.ts": f"import go from {text};\n"})

    assert found(edit({index: "export class Go {}\n"})) == [("web/panels/a.ts", 1, uses("Go", index))]


def test_a_workspace_package(stage: Stage, edit: Edit) -> None:
    index = "packages/ui/src/index.ts"
    stage(
        {
            # RIP follows a package's name only where the configuration says how.
            "tsconfig.json": '{"compilerOptions": {"paths": {"@acme/ui": ["./packages/ui/src"]}}}',
            "packages/ui/package.json": '{"name": "@acme/ui", "main": "./src/index.ts"}',
            index: "export const Button = 1;\nexport default 1;\n",
            "packages/app/package.json": '{"name": "@acme/app"}',
            "packages/app/a.ts": 'import { Button } from "@acme/ui";\n',
            "packages/app/b.ts": 'import ui from "@acme/ui";\n',
        }
    )

    assert [item[0] for item in found(edit({index: "export const Panel = 1;\n"}))] == [
        "packages/app/a.ts",
        "packages/app/b.ts",
    ]


def test_two_names_of_one_file_are_one_finding(stage: Stage, edit: Edit) -> None:
    text = "from app.tokens import keep\nfrom app.tokens import count, keep as k\n"
    stage(PYTHON | {SERVICE: text})

    assert found(edit({TOKENS: "x = 1\n"})) == [(SERVICE, 1, uses("keep and count", TOKENS))]


def test_a_name_that_was_imported_and_defined_is_told_once(stage: Stage, edit: Edit) -> None:
    both = "try:\n    from fast import count\nexcept ImportError:\n    def count(): ...\n"
    stage(PYTHON | {TOKENS: both + "def old(): ...\n"})

    assert found(edit({TOKENS: "x = 1\n"})) == [(SERVICE, 3, uses("count", TOKENS))]


def test_a_name_used_through_its_module(stage: Stage, edit: Edit) -> None:
    stage(
        PYTHON
        | {
            SERVICE: "",
            "app/a.py": "from app import tokens\n\nprint(tokens.count('x'))\n",
            "app/b.py": "import app.tokens as t\n\nprint(t.count.x, t.keep)\n",
            "app/c.py": "import app.tokens\n\nprint(app.tokens.count('x'))\n",
            "app/d.py": "from app import tokens\n\nprint(tokens.keep(), tokens.counted)\n",
        }
    )

    assert [item[:2] for item in found(edit({TOKENS: KEPT}))] == [
        ("app/a.py", 3), ("app/b.py", 3), ("app/c.py", 3),
    ]  # fmt: skip


# --- re-exports ---------------------------------------------------------------------


def test_a_dropped_reexport_that_is_still_imported(stage: Stage, edit: Edit) -> None:
    stage(
        PYTHON
        | {
            "app/__init__.py": "from app.tokens import (\n    count,\n    keep,\n)\n",
            SERVICE: "from app import count\n",
        }
    )

    report = edit({"app/__init__.py": "from app.tokens import (\n    keep,\n)\n"})

    assert found(report) == [(SERVICE, 1, uses("count", "app/__init__.py"))]


@pytest.mark.parametrize(
    "old", ['export { count } from "./tokens";\n', 'export * from "./tokens";\n']
)
def test_a_dropped_typescript_reexport(stage: Stage, edit: Edit, old: str) -> None:
    index = "web/lib/index.ts"
    stage(TYPESCRIPT | {index: old, PANEL: 'import { count } from "@/lib";\n'})

    assert found(edit({index: "export const a = 1;\n"})) == [(PANEL, 1, uses("count", index))]


def test_a_dropped_import_that_nobody_took_from_there(stage: Stage, edit: Edit) -> None:
    stage(PYTHON | {"app/other.py": "import json\nfrom app import tokens\n\nprint(tokens.keep())\n"})

    assert found(edit({TOKENS: PYTHON[TOKENS].removeprefix("import json\n")})) == []


def test_a_name_that_everybody_has_is_looked_for_beside_its_module(
    stage: Stage, edit: Edit, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(removed_names, "MAX_FILES", 3)
    monkeypatch.setattr(removed_names, "FEW_FILES", 2)
    stage(PYTHON | {f"app/x{n}.py": "import json\n" for n in range(5)})
    stage({SERVICE: "from app.tokens import json\n"})

    report = edit({TOKENS: PYTHON[TOKENS].removeprefix("import json\n")})

    assert found(report) == [(SERVICE, 1, uses("json", TOKENS))]


def test_what_a_package_passes_on_is_followed(stage: Stage, edit: Edit) -> None:
    stage(
        PYTHON
        | {"app/__init__.py": "from app.tokens import count\n", SERVICE: "from app import count\n"}
    )

    assert [item[0] for item in found(edit({TOKENS: KEPT}))] == ["app/__init__.py", SERVICE]


def test_what_a_star_in_an_index_file_passes_on_is_followed(stage: Stage, edit: Edit) -> None:
    stage(
        TYPESCRIPT
        | {"web/lib/index.ts": 'export * from "./tokens";\n', PANEL: 'import { count } from "@/lib";\n'}
    )

    assert found(edit({LIB: TS_KEPT})) == [(PANEL, 1, uses("count", LIB))]


# --- files that are gone ---------------------------------------------------------------


def test_a_deleted_file(stage: Stage, edit: Edit) -> None:
    stage(
        PYTHON
        | {
            "app/whole.py": "import app.tokens\n",
            "app/star.py": "from app.tokens import *\n",
            "app/from.py": "from app import tokens\n",
        }
    )

    gone = f"imports {TOKENS}, which this commit removes"
    assert found(edit({TOKENS: None})) == [
        ("app/from.py", 1, gone),
        (SERVICE, 3, uses("count", TOKENS)),
        ("app/star.py", 1, gone),
        ("app/whole.py", 1, gone),
    ]


def test_a_moved_file(repo: Path, stage: Stage, edit: Edit) -> None:
    stage(PYTHON)
    commit(repo)
    git(repo, "mv", TOKENS, "app/text.py")

    assert found(review(repo)) == [(SERVICE, 3, uses("count", TOKENS))]

    stage({SERVICE: "from app.text import count\n"})
    assert found(review(repo)) == []


def test_a_moved_typescript_file(repo: Path, stage: Stage) -> None:
    stage(TYPESCRIPT | {"web/ui/b.ts": 'import "../lib/tokens";\nimport * as t from "@/lib/tokens";\n'})
    commit(repo)
    git(repo, "mv", LIB, "web/lib/text.ts")

    assert found(review(repo)) == [
        (PANEL, 1, uses("count", LIB)),
        ("web/ui/b.ts", 1, f"imports {LIB}, which this commit removes"),
    ]


def test_a_module_that_became_a_package(repo: Path, stage: Stage) -> None:
    stage(PYTHON | TYPESCRIPT)
    commit(repo)
    git(repo, "rm", "-q", TOKENS, LIB)
    stage({"app/tokens/__init__.py": PYTHON[TOKENS], "web/lib/tokens.tsx": TYPESCRIPT[LIB]})
    assert found(review(repo)) == []

    stage({"app/tokens/__init__.py": KEPT, "web/lib/tokens.tsx": TS_KEPT})
    assert [item[0] for item in found(review(repo))] == [SERVICE, PANEL]


def test_a_module_that_became_a_folder(repo: Path, stage: Stage, edit: Edit) -> None:
    """Without an ``__init__.py``: Python can still import the folder."""

    files = {
        "app/fine.py": "from app import tokens\nfrom app.tokens import words\n"
        "import app.tokens.words\nfrom app.tokens.words import count\n",
        "app/lost.py": "from app.tokens import other\n",
    }
    stage(PYTHON | files)

    report = edit({TOKENS: None, "app/tokens/words.py": PYTHON[TOKENS]})

    assert found(report) == [
        ("app/lost.py", 1, f"imports {TOKENS}, which this commit removes"),
        (SERVICE, 3, uses("count", TOKENS)),
    ]
    assert impact_files(repo) == {"app/lost.py", SERVICE}


@pytest.mark.parametrize(
    "importer",
    [
        "from app import tokens\n\ntokens.count(1)\n",
        "import app.tokens\n\napp.tokens.count(1)\n",
        "import app.tokens as t\n\nt.count(1)\n",
        "try:\n    from app import tokens\nexcept ImportError:\n    pass\ntokens.count(1)\n",
    ],
)
@pytest.mark.parametrize("left", ["app/tokens/words.py", "app/tokens/words.json"])
def test_a_use_of_a_module_that_became_a_folder(
    stage: Stage, edit: Edit, importer: str, left: str
) -> None:
    stage(PYTHON | {SERVICE: importer})

    report = edit({TOKENS: None, left: "1\n"})

    line = importer.count("\n")
    assert found(report) == [(SERVICE, line, uses("count", TOKENS))]


@pytest.mark.parametrize("left", ["app/tokens/count.py", "app/tokens/count/a.py"])
def test_a_use_of_a_module_whose_name_is_a_file_now(
    stage: Stage, edit: Edit, left: str
) -> None:
    stage(PYTHON | {SERVICE: "from app import tokens\n\ntokens.count(1)\n"})

    assert found(edit({TOKENS: None, left: "x = 1\n"})) == []


def test_a_use_of_a_package_without_its_init_file(stage: Stage, edit: Edit) -> None:
    init = "app/__init__.py"
    text = "import app\n\napp.count(1)\napp.tokens\n"
    stage(PYTHON | {init: "def count(): ...\n", SERVICE: "", "use.py": text})

    assert found(edit({init: None})) == [("use.py", 3, uses("count", init))]


def test_guards_around_a_module_that_became_a_folder(stage: Stage, edit: Edit) -> None:
    text = "try:\n    from app.tokens import count\nexcept {}:\n    pass\n"
    files = {"app/a.py": text.format("ImportError"), "app/b.py": text.format("ModuleNotFoundError")}
    stage(PYTHON | files | {SERVICE: ""})

    # The folder is there, so what fails is the name.
    report = edit({TOKENS: None, "app/tokens/words.py": "x = 1\n"})

    assert found(report) == [("app/b.py", 2, uses("count", TOKENS))]


def test_a_package_that_lost_only_its_init_file(stage: Stage, edit: Edit) -> None:
    stage(PYTHON | {"app/all.py": "import app\nfrom app import tokens\nfrom .. import app\n"})

    assert found(edit({"app/__init__.py": None})) == []


# --- silent --------------------------------------------------------------------------------


def test_an_importer_updated_in_the_same_commit(stage: Stage, edit: Edit) -> None:
    stage(PYTHON | TYPESCRIPT)

    report = edit(
        {TOKENS: KEPT, SERVICE: "count = 1\n", LIB: TS_KEPT, PANEL: "const count = 1;\n"}
    )

    assert found(report) == []


def test_an_importer_fixed_but_not_staged(repo: Path, stage: Stage, edit: Edit) -> None:
    stage(PYTHON)
    edit({TOKENS: KEPT})
    (repo / SERVICE).write_text("", encoding="utf-8")

    assert [item[0] for item in found(review(repo))] == [SERVICE]


def test_a_name_that_is_imported_now(stage: Stage, edit: Edit) -> None:
    stage(PYTHON | TYPESCRIPT)

    report = edit(
        {
            TOKENS: "from app.text import count\n" + KEPT,
            "app/text.py": "def count(text): ...\n",
            LIB: 'export { count } from "./text";\n',
            "web/lib/text.ts": "export const count = 1;\n",
        }
    )

    assert found(report) == []


def test_the_same_name_from_elsewhere(stage: Stage, edit: Edit) -> None:
    stage(
        PYTHON
        | TYPESCRIPT
        | {
            SERVICE: "from app.other import count\n",
            "app/other.py": "count = 1\n",
            "app/local.py": "import app.tokens\n\ncount = 'app.tokens.count'\n",
            PANEL: 'import { count } from "./other";\nimport { keep } from "@/lib/tokens";\n',
            "web/ui/other.ts": "export const count = 1;\n",
        }
    )

    assert found(edit({TOKENS: KEPT, LIB: TS_KEPT})) == []


def test_a_name_that_moved_to_another_file_of_the_same_index(stage: Stage, edit: Edit) -> None:
    index = 'export * from "./tokens";\nexport * from "./text";\n'
    stage(
        TYPESCRIPT
        | {
            "web/lib/index.ts": index,
            "web/lib/text.ts": "export const a = 1;\n",
            PANEL: 'import { count } from "@/lib";\n',
        }
    )

    assert found(edit({LIB: TS_KEPT, "web/lib/text.ts": "export const count = 1;\n"})) == []


def test_a_submodule_that_the_package_no_longer_imports(stage: Stage, edit: Edit) -> None:
    stage(
        PYTHON
        | {"app/__init__.py": "from app import tokens\n", SERVICE: "from app import tokens\n"}
    )

    assert found(edit({"app/__init__.py": "x = 1\n"})) == []


def test_a_method_is_left_to_impact(stage: Stage, edit: Edit) -> None:
    text = "class count:\n    def a(self): ...\n    def b(self): ...\n"
    stage(PYTHON | {TOKENS: text})

    assert found(edit({TOKENS: text.replace("    def b(self): ...\n", "")})) == []


def test_a_guarded_import(stage: Stage, edit: Edit) -> None:
    guarded = "try:\n    from app.tokens import count\nexcept ImportError:\n    count = None\n"
    stage(
        PYTHON
        | {
            SERVICE: guarded,
            "app/raises.py": guarded.replace("count = None", "raise"),
            "app/broad.py": guarded.replace("ImportError", "Exception"),
            "app/also.py": guarded + "from app.tokens import count\n",
        }
    )

    assert [item[0] for item in found(edit({TOKENS: KEPT}))] == [
        "app/also.py", "app/broad.py", "app/raises.py",
    ]  # fmt: skip


@pytest.mark.parametrize(
    ("change", "expected"), [({TOKENS: KEPT}, [SERVICE]), ({TOKENS: None}, [])]
)
def test_a_guard_for_missing_modules_only(
    stage: Stage, edit: Edit, change: dict[str, str | None], expected: list[str]
) -> None:
    text = "try:\n    from app.tokens import count\nexcept ModuleNotFoundError:\n    pass\n"
    stage(PYTHON | {SERVICE: text})

    assert [item[0] for item in found(edit(change))] == expected


def test_a_guarded_import_of_a_name_that_a_package_still_says(stage: Stage, edit: Edit) -> None:
    # Followed through files that git grep did not name.
    text = "try:\n    from app.front import count\nexcept ImportError:\n    pass\n"
    front = "from app.tokens import *\n"
    stage(PYTHON | {SERVICE: text, "app/front/__init__.py": front})

    assert found(edit({TOKENS: KEPT})) == []


def test_a_guarded_import_of_a_deleted_file(stage: Stage, edit: Edit) -> None:
    stage(PYTHON | {SERVICE: "try:\n    import app.tokens\nexcept ImportError:\n    pass\n"})

    assert found(edit({TOKENS: None})) == []


def test_a_repository_without_a_commit(repo: Path, stage: Stage) -> None:
    stage(PYTHON)

    assert found(review(repo)) == []


# --- --impact names the same files ------------------------------------------------------


@pytest.mark.parametrize(
    ("project", "change"),
    [
        (
            PYTHON
            | {
                "app/__init__.py": "from app.tokens import count\n",
                "app/a.py": "from app import count\n",
                "app/b.py": "from app import tokens\n\nprint(tokens.count('x'))\n",
                "app/c.py": "from app.tokens import keep\n",
            },
            {TOKENS: KEPT},
        ),
        (
            PYTHON | {"app/a.py": "import app.tokens\n", "app/b.py": "from .tokens import keep\n"},
            {TOKENS: None, "app/text.py": KEPT, "app/b.py": "from .text import keep\n"},
        ),
        (
            TYPESCRIPT
            | {
                "web/lib/index.ts": 'export * from "./tokens";\nexport { x } from "./x";\n',
                "web/lib/x.ts": "export const x = 1;\n",
                "web/ui/a.ts": 'import { count } from "@/lib";\n',
                "web/ui/b.ts": 'import { x } from "../lib";\n',
                "web/ui/c.ts": 'import { keep } from "@/lib/tokens";\n',
            },
            {LIB: TS_KEPT, "web/lib/index.ts": 'export * from "./tokens";\n'},
        ),
    ],
)
def test_impact_names_the_same_files(
    repo: Path,
    stage: Stage,
    edit: Edit,
    project: dict[str, str],
    change: dict[str, str | None],
) -> None:
    stage(project)

    ours = {item[0] for item in found(edit(change))}

    assert len(ours) >= 2
    assert ours == impact_files(repo)


# --- what is started, read and loaded -----------------------------------------------------


def _git_calls(monkeypatch: pytest.MonkeyPatch) -> list[tuple[list[str], bytes]]:
    calls: list[tuple[list[str], bytes]] = []
    real_run = review_git.subprocess.run

    def recorded(args: list[str], **kwargs: Any) -> Any:
        completed = real_run(args, **kwargs)
        calls.append((args, completed.stdout))
        return completed

    monkeypatch.setattr(review_git.subprocess, "run", recorded)
    return calls


def test_both_checks_together_start_git_a_few_times(
    repo: Path, stage: Stage, edit: Edit, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Starting git is most of the time that the checks take."""

    rules = rule(files=("app/service.py",), cannot_import=("app/tokens.py",))
    stage(PYTHON | TYPESCRIPT | {RULES: rules})
    calls = _git_calls(monkeypatch)

    edit({TOKENS: KEPT, LIB: TS_KEPT})

    names = [next(arg for arg in args[1:] if arg[0] not in "-c") for args, _ in calls]
    assert names.count("ls-tree") == 1
    # The second one is for names that a file only passed on.
    assert names.count("grep") <= 2
    assert names.count("ls-files") == 1
    assert "cat-file" not in names


def test_names_made_at_run_time_are_unknown(repo: Path, stage: Stage, edit: Edit) -> None:
    stage(PYTHON | TYPESCRIPT)

    report = edit(
        {TOKENS: "globals()['count'] = len\n", LIB: "exports.count = (t) => t.length;\n"}
    )

    assert found(report) == []
    assert impact_files(repo) == set()


@pytest.mark.parametrize(
    ("old", "new"),
    [
        ("from app.other import (\n    count, keep,\n)\n", "from app.other import (\n    keep,\n)\n"),
        ("from app.other import (\n    keep,\n    count)\n", "from app.other import (\n    keep)\n"),
        ("from app.other import (\n    x as count, keep,\n)\n", "from app.other import (\n    keep,\n)\n"),
        ("from app.other import (\n    count, keep,  # both\n)\n", "from app.other import (\n    keep,\n)\n"),
        ("from app.other import keep, \\\n    count\n", "from app.other import keep\n"),
    ],
)
def test_several_names_on_a_line_of_an_import_list(
    stage: Stage, edit: Edit, old: str, new: str
) -> None:
    stage(PYTHON | {"app/other.py": PYTHON[TOKENS] + "x = 1\n", TOKENS: old})

    assert found(edit({TOKENS: new})) == [(SERVICE, 3, uses("count", TOKENS))]


@pytest.mark.parametrize(
    "line", ["  count, keep,", "  type count,", "  a as count, keep,", "  type a as count, keep", "  count, /* x */"]
)
def test_several_names_on_a_line_of_an_export_list(stage: Stage, edit: Edit, line: str) -> None:
    old = f'export {{\n{line}\n  other,\n}} from "./other";\n'
    stage(TYPESCRIPT | {"web/lib/other.ts": TYPESCRIPT[LIB], LIB: old})

    report = edit({LIB: 'export {\n  other,\n} from "./other";\n'})

    assert found(report) == [(PANEL, 1, uses("count", LIB))]


@pytest.mark.parametrize(
    "line",
    ["    return count", "    pass", "    count(x)", "        raise", "    count.x = 1", "", "    }"],
)
def test_ordinary_lines_do_not_start_the_check(line: str) -> None:
    assert not removed_names._may_remove(line, is_python=True)


@pytest.mark.parametrize(
    "line", ["  return count;", "  break", "  count(x);", "  x = 1;", "  a.b = c,", "  }", "  a => b,"]
)
def test_ordinary_typescript_lines_do_not_start_the_check(line: str) -> None:
    assert not removed_names._may_remove(line, is_python=False)


@pytest.mark.parametrize("name", ["pass", "raise"])
def test_a_typescript_name_that_is_a_word_of_python(stage: Stage, edit: Edit, name: str) -> None:
    stage(
        TYPESCRIPT
        | {
            "web/lib/other.ts": f"export const {name} = 1;\nexport const other = 1;\n",
            LIB: f'export {{\n  {name},\n  other,\n}} from "./other";\n',
            PANEL: f'import {{ {name} }} from "../lib/tokens";\n',
        }
    )

    report = edit({LIB: 'export {\n  other,\n} from "./other";\n'})

    assert found(report) == [(PANEL, 1, uses(name, LIB))]


@pytest.mark.parametrize(
    "line", ["  count = 1,", "  a: count,", "  a: count = 1,", "  count", "  ...count", "  a: count"]
)
def test_a_line_of_a_taken_apart_export(stage: Stage, edit: Edit, line: str) -> None:
    stage(TYPESCRIPT | {LIB: f"export const {{\n  other,\n{line}\n}} = make();\n"})

    report = edit({LIB: "export const {\n  other,\n} = make();\n"})

    assert found(report) == [(PANEL, 1, uses("count", LIB))]


@pytest.mark.parametrize("size", [100_000])
def test_a_line_made_to_be_slow_is_looked_at_quickly(size: int) -> None:
    units = (" ", "a", "a ", "a,", "a as ", ",", " ,", "(", "[*", "...", "a:", ";", "=", "==", ".", "a.", "#", "\t")
    starts = ("", " x", "x", "    type ", "(", "} ", "[")
    started = time.perf_counter()

    for start, unit, end in itertools.product(starts, units, ("", "!", "as", ",")):
        text = start + unit * (size // len(unit)) + end
        removed_names._may_remove(text, is_python=True)
        removed_names._may_remove(text, is_python=False)

    assert time.perf_counter() - started < 10


def test_only_source_files_start_the_check(
    repo: Path, stage: Stage, edit: Edit, monkeypatch: pytest.MonkeyPatch
) -> None:
    stage(PYTHON | {"notes.md": "count = 1\n"})
    looked_at: list[str] = []
    monkeypatch.setattr(
        removed_names,
        "_may_remove",
        lambda line, **_: bool(looked_at.append(line)),
    )

    edit({"notes.md": ""})

    assert looked_at == []


@pytest.mark.parametrize("attribute", ["-diff", "binary"])
def test_files_that_git_shows_no_difference_of(
    stage: Stage, edit: Edit, attribute: str
) -> None:
    stage(PYTHON | TYPESCRIPT | {".gitattributes": f"*.py {attribute}\n*.ts* {attribute}\n"})

    report = edit({TOKENS: KEPT, LIB: TS_KEPT})

    assert found(report) == [
        (SERVICE, 3, uses("count", TOKENS)),
        (PANEL, 1, uses("count", LIB)),
    ]


def test_files_with_a_nul_byte_are_named(stage: Stage, edit: Edit) -> None:
    stage(PYTHON | {"app/odd.py": "from app.tokens import count\n# \0\n"})

    report = edit({TOKENS: KEPT})

    assert [item[0] for item in found(report)] == [SERVICE]
    assert [item.path for item in report.names_not_compared] == ["app/odd.py"]


def test_a_changed_file_with_a_nul_byte_is_named(stage: Stage, edit: Edit) -> None:
    stage(PYTHON)

    assert [i.path for i in edit({TOKENS: KEPT + "# \0\n"}).names_not_compared] == [TOKENS]


SECRET_TEXT = "RIP_CANARY_" + "77c1"
CONFIG = "web/tsconfig.json"


@pytest.mark.parametrize("change", [{LIB: TS_KEPT}, {LIB: None}])
def test_an_unreadable_configuration_is_named(
    stage: Stage, edit: Edit, change: dict[str, str | None]
) -> None:
    """Without it nobody can say where ``@/lib/tokens`` leads."""

    stage(TYPESCRIPT | {CONFIG: "{ broken"})

    report = edit(change)

    assert found(report) == []
    assert [item.path for item in report.names_not_compared] == [CONFIG]
    assert CONFIG in render_text(report)


@pytest.mark.parametrize(
    "importer",
    [
        'import { count } from "../lib/tokens";\n',
        'import { other } from "@/lib/tokens";\nconst count = 1;\n',
        "const count = 1;\n",
    ],
)
def test_an_unreadable_configuration_that_does_not_matter(
    stage: Stage, edit: Edit, importer: str
) -> None:
    stage(TYPESCRIPT | {CONFIG: "{ broken", PANEL: importer})

    assert edit({LIB: TS_KEPT}).names_not_compared == ()


@pytest.mark.parametrize(
    "importer",
    [
        "from app import tokens\n\ntokens = tokens.keep()\ntokens.count\n",
        "from app import tokens as t\n\n\ndef f():\n    t = make()\n    return t.count\n",
        "from app import tokens\n\n\ndef f(tokens):\n    return tokens.count\n",
        "from app import tokens\n\n[tokens.count for tokens in ()]\n",
    ],
)
def test_a_module_name_that_means_something_else(
    repo: Path, stage: Stage, edit: Edit, importer: str
) -> None:
    stage(PYTHON | {SERVICE: importer})

    assert found(edit({TOKENS: KEPT})) == []
    assert impact_files(repo) == set()


@pytest.mark.parametrize(
    ("importer", "line"),
    [
        ("from app import tokens\n\ntokens.count('x')\n", 3),
        ("import app.tokens\n\napp.tokens.count('x')\n", 3),
        ("import app.tokens as t\n\n\ndef f():\n    return t.count.x\n", 5),
        ("def f():\n    from . import tokens\n    return tokens.count\n", 3),
        ("try:\n    from app import tokens\nexcept OSError:\n    tokens = None\ntokens.count\n", 5),
        ("from app.tokens import *\n\nprint(count('x'))\n", 3),
        ("from app.front import *\n\nprint(count('x'))\n", 3),
        ("from app.tokens import *\n\n\ndef f():\n    return [count for _ in ()]\n", 5),
    ],
)
def test_a_use_that_no_import_names(
    repo: Path, stage: Stage, edit: Edit, importer: str, line: int
) -> None:
    stage(PYTHON | {SERVICE: importer, "app/front.py": "from app.tokens import *\n"})

    assert found(edit({TOKENS: KEPT})) == [(SERVICE, line, uses("count", TOKENS))]
    assert impact_files(repo) == {SERVICE}


@pytest.mark.parametrize(
    "importer",
    [
        "from app.tokens import *\n\nprint(keep())\n",
        "from app.tokens import *\n\ncount = 1\nprint(count)\n",
        "from app.tokens import *\nfrom app.other import *\n\nprint(count('x'))\n",
        "from app.tokens import *\nfrom app.other import count\n\nprint(count('x'))\n",
        "from app.tokens import *\n\n\ndef f(count):\n    return count\n",
    ],
)
def test_a_star_import_that_still_works(
    repo: Path, stage: Stage, edit: Edit, importer: str
) -> None:
    stage(PYTHON | {SERVICE: importer, "app/other.py": PYTHON[TOKENS]})

    assert found(edit({TOKENS: KEPT})) == []
    assert impact_files(repo) == set()


def test_a_star_import_of_a_name_that_python_has_too(stage: Stage, edit: Edit) -> None:
    """Without it, ``max`` is Python's own again."""

    old = "def max(): ...\ndef keep(): ...\n"
    stage(
        PYTHON
        | {
            TOKENS: old,
            SERVICE: "from app.tokens import *\n\nmax()\n",
            "app/a.py": "from app import tokens\n\ntokens.max()\n",
            "app/b.py": "from app.tokens import max\n",
        }
    )

    assert [item[0] for item in found(edit({TOKENS: "def keep(): ...\n"}))] == [
        "app/a.py",
        "app/b.py",
    ]


@pytest.mark.parametrize(
    ("front", "expected"),
    [
        ("from app.tokens import *\n", {SERVICE}),
        ("from app.tokens import *\nfrom app.other import *\n", set()),
        ("from app.tokens import *\ncount = 1\n", set()),
        ("count = 1\nfrom app.tokens import *\n", set()),
        ("from app.other import *\n", set()),
    ],
)
def test_an_import_from_a_file_with_an_import_star(
    repo: Path, stage: Stage, edit: Edit, front: str, expected: set[str]
) -> None:
    files = {
        "app/front.py": front,
        "app/other.py": PYTHON[TOKENS],
        SERVICE: "from app.front import count\n\ncount(1)\n",
    }
    stage(PYTHON | files)

    report = edit({TOKENS: KEPT})

    assert {item[0] for item in found(report)} == expected
    assert impact_files(repo) == expected


@pytest.mark.parametrize(
    "importer",
    ["from app.front import count\n\ncount(1)\n", "from app.front import *\n\ncount(1)\n"],
)
@pytest.mark.parametrize(
    ("more", "is_lost"),
    [
        ("def __getattr__(name): ...\n", False),
        ("def _getattr(name): ...\n", True),
        ("globals()['count'] = 1\n", False),
        ("globals()['other'] = 1\n", True),
        ("for name in NAMES:\n    globals()[name] = 1\n", False),
        ("from numpy import *\n", False),
        ("from numpy import array\n", True),
        ("from app.words import *\n", True),
        ("from app.inner import *\n", False),
    ],
)
def test_a_file_between_that_may_still_have_the_name(
    repo: Path, stage: Stage, edit: Edit, importer: str, more: str, is_lost: bool
) -> None:
    files = {
        "app/front.py": f"from app.tokens import *\n{more}",
        "app/words.py": "x = 1\n",
        "app/inner.py": "from numpy import *\n",
        SERVICE: importer,
    }
    stage(PYTHON | files)

    report = edit({TOKENS: KEPT})

    expected = {SERVICE} if is_lost else set()
    assert {item[0] for item in found(report)} == expected
    assert impact_files(repo) == expected


@pytest.mark.parametrize(
    ("child", "more", "is_lost"),
    [
        ("count.py", "", False),
        ("count/__init__.py", "", False),
        ("count/a.py", "", False),
        ("counts.py", "", True),
        ("a.py", "from numpy import *\n", False),
        ("a.py", "from .a import *\n", True),
        ("a.py", "def __getattr__(name): ...\n", False),
    ],
)
def test_a_package_between_that_has_a_file_of_the_name(
    repo: Path, stage: Stage, edit: Edit, child: str, more: str, is_lost: bool
) -> None:
    files = {
        "app/front/__init__.py": f"from app.tokens import *\n{more}",
        f"app/front/{child}": "x = 1\n",
        SERVICE: "from app.front import count\n\ncount\n",
    }
    stage(PYTHON | files)

    report = edit({TOKENS: KEPT})

    expected = {SERVICE} if is_lost else set()
    assert {item[0] for item in found(report)} == expected
    assert impact_files(repo) == expected


@pytest.mark.parametrize(
    ("more", "is_lost"),
    [
        ("from numpy import *\n", False),
        ("globals()['count'] = 1\n", False),
        ("globals()['other'] = 1\n", True),
        ("from app.gone import *\n", True),
    ],
)
def test_an_importer_with_a_star_that_may_still_have_the_name(
    repo: Path, stage: Stage, edit: Edit, more: str, is_lost: bool
) -> None:
    text = f"from app.tokens import *\n{more}\ncount(1)\n"
    stage(PYTHON | {SERVICE: text, "app/gone.py": "x = 1\n"})

    report = edit({TOKENS: KEPT, "app/gone.py": None})

    assert any("count" in item[2] for item in found(report)) == is_lost
    assert impact_files(repo) == ({SERVICE} if is_lost else set())


@pytest.mark.parametrize("new", [None, ""])
def test_a_package_that_no_longer_passes_a_name_on(
    stage: Stage, edit: Edit, new: str | None
) -> None:
    """The file behind it still has the name, which helps nobody."""

    init = "app/front/__init__.py"
    files = {
        init: "from app.tokens import count\n",
        "app/front/a.py": "x = 1\n",
        SERVICE: "from app.front import count\n",
    }
    stage(PYTHON | files)

    assert found(edit({init: new})) == [(SERVICE, 1, uses("count", init))]


def test_an_import_from_the_file_itself_beside_one_that_may_have_it(
    repo: Path, stage: Stage, edit: Edit
) -> None:
    front = "from app.tokens import *\nfrom numpy import *\n"
    text = "from app.front import count\nfrom app.tokens import count\n"
    stage(PYTHON | {"app/front.py": front, SERVICE: text})

    assert found(edit({TOKENS: KEPT})) == [(SERVICE, 2, uses("count", TOKENS))]
    assert impact_files(repo) == {SERVICE}


def test_a_use_through_the_module_beside_an_unknown_star(
    repo: Path, stage: Stage, edit: Edit
) -> None:
    text = "from app import tokens\nfrom app.tokens import *\nfrom numpy import *\n\ntokens.count(1)\n"
    stage(PYTHON | {SERVICE: text})

    assert found(edit({TOKENS: KEPT})) == [(SERVICE, 5, uses("count", TOKENS))]
    assert impact_files(repo) == {SERVICE}


def test_a_star_import_brings_only_what_the_file_offers(stage: Stage, edit: Edit) -> None:
    old = "__all__ = ['keep']\n" + PYTHON[TOKENS] + "def _own(): ...\n"
    stage(PYTHON | {TOKENS: old, SERVICE: "from app.tokens import *\n\ncount\n_own\n"})

    assert found(edit({TOKENS: "__all__ = ['keep']\n" + KEPT})) == []


def test_a_chain_too_long_to_follow_stops_nothing(stage: Stage, edit: Edit) -> None:
    chain = "a0 = tokens\n" + "".join(f"a{n + 1} = a{n}.x\n" for n in range(3000))
    text = f"from app import tokens\n{chain}a3000.count\ntokens.count\n"
    stage(PYTHON | {SERVICE: text})

    assert found(edit({TOKENS: KEPT})) == [(SERVICE, 3004, uses("count", TOKENS))]


def test_a_name_passed_on_and_used_through_the_module(stage: Stage, edit: Edit) -> None:
    text = "from app import tokens\n\ntokens.json.dumps(1)\n"
    stage(PYTHON | {SERVICE: text, "app/a.py": "from app.tokens import *\n\njson.dumps(1)\n"})

    assert [item[:2] for item in found(edit({TOKENS: PYTHON[TOKENS][12:]}))] == [
        ("app/a.py", 3),
        (SERVICE, 3),
    ]


@pytest.mark.parametrize(
    "name",
    ["GIT_LITERAL_PATHSPECS", "GIT_GLOB_PATHSPECS", "GIT_NOGLOB_PATHSPECS", "GIT_ICASE_PATHSPECS"],
)
def test_the_users_way_of_naming_files_changes_nothing(
    stage: Stage, edit: Edit, monkeypatch: pytest.MonkeyPatch, name: str
) -> None:
    stage(PYTHON | TYPESCRIPT)
    monkeypatch.setenv(name, "1")

    assert len(found(edit({TOKENS: KEPT, LIB: TS_KEPT}))) == 2


@pytest.mark.parametrize(
    ("importer", "text"),
    [("web/a/b/use.ts", '"../.."'), ("web/a/b/use.ts", '"../../"'), ("other/use.ts", '"#start"')],
)
def test_other_ways_to_name_an_index_file(
    stage: Stage, edit: Edit, importer: str, text: str
) -> None:
    config = '{"compilerOptions": {"paths": {"#start": ["./web/index.ts"]}}}'
    stage(
        {
            "tsconfig.json": config,
            "web/index.ts": "export default 1;\n",
            importer: f"import go from {text};\n",
        }
    )

    assert [item[0] for item in found(edit({"web/index.ts": "export const a = 1;\n"}))] == [importer]


def _modules(repo: Path, *, returncode: int = 0) -> set[str]:
    """What a fresh process loads for the real command."""

    result = subprocess.run(
        [sys.executable, "-X", "importtime", "-P", "-m", "app.cli", "review", "--staged"],
        cwd=repo,
        env={**os.environ, "PYTHONPATH": str(BACKEND)},
        capture_output=True,
        check=False,
    )
    assert result.returncode == returncode, result.stderr[-2000:]
    return {
        line.split("|")[-1].strip()
        for line in result.stderr.decode("utf-8", "replace").splitlines()
        if "|" in line
    }


def test_a_commit_that_removes_nothing_starts_nothing(
    repo: Path, stage: Stage, edit: Edit, monkeypatch: pytest.MonkeyPatch
) -> None:
    stage(PYTHON | TYPESCRIPT | {"notes.md": "count = 1\n"})
    calls = _git_calls(monkeypatch)

    edit(
        {
            TOKENS: PYTHON[TOKENS].replace("return 2", "return 3") + "def new(): ...\n",
            LIB: TYPESCRIPT[LIB].replace("  return", "  // x\n  return") + "export const n = 1;\n",
            "notes.md": "",
        }
    )

    assert not any("grep" in args or "cat-file" in args for args, _ in calls)
    # The names of the tracked files are asked for once, for all checks.
    assert len([args for args, _ in calls if "ls-files" in args]) == 1
    assert not any(name.startswith("app.graph") for name in _modules(repo))


@pytest.mark.parametrize("language", ["python", "typescript"])
def test_the_real_command_loads_only_light_modules(
    repo: Path, stage: Stage, edit: Edit, language: str
) -> None:
    stage(PYTHON | TYPESCRIPT)
    report = edit({TOKENS: KEPT} if language == "python" else {LIB: TS_KEPT})

    assert len(found(report)) == 1
    loaded = _modules(repo)
    assert "app.graph.removed" in loaded
    assert ("tree_sitter" in loaded) == (language == "typescript")
    assert [name for name in loaded if name.startswith(HEAVY)] == []


def test_secret_files_are_never_read(
    repo: Path, stage: Stage, edit: Edit, monkeypatch: pytest.MonkeyPatch
) -> None:
    hidden = 'import { count } from "@/lib/tokens"; // HIDDEN_TEXT\n'
    stage(TYPESCRIPT | {"web/.env.ts": hidden, "web/id_rsa.js": hidden})
    calls = _git_calls(monkeypatch)

    report = edit({LIB: TS_KEPT})

    assert [item[0] for item in found(report)] == [PANEL]
    [grep] = [(args, output) for args, output in calls if "grep" in args]
    assert ":(exclude,literal)web/.env.ts" in grep[0]
    assert b".env.ts" not in grep[1] and b"id_rsa" not in grep[1]
    assert not any(b"HIDDEN_TEXT" in output for _, output in calls)


def test_a_secret_like_importer_is_named(
    stage: Stage, edit: Edit, monkeypatch: pytest.MonkeyPatch
) -> None:
    stage(PYTHON | {"app/.env.py": f"from app.tokens import count  # {SECRET_TEXT}\n"})
    calls = _git_calls(monkeypatch)

    report = edit({TOKENS: KEPT})

    assert [item.path for item in report.names_not_compared] == ["app/.env.py"]
    assert SECRET_TEXT not in render_text(report) + render_json(report)
    assert not any(SECRET_TEXT.encode() in output for _, output in calls)
    assert edit({TOKENS: KEPT + "x = 1\n"}).names_not_compared == ()


def test_a_staged_secret_file_skips_the_check(repo: Path, stage: Stage, edit: Edit) -> None:
    stage(PYTHON)
    report = edit({TOKENS: KEPT, ".env": "A=1\n"})

    assert report.not_run == (
        NotRun("removed names", "a staged secret file already blocks this commit"),
    )
    assert report.exit_code == 1


def test_no_line_of_code_and_no_control_character_is_shown(stage: Stage, edit: Edit) -> None:
    odd = "app/od\u202ed.py"
    stage(PYTHON | {odd: "from app.tokens import count  # CODE_TEXT\n"})

    report = edit({TOKENS: KEPT})

    text = render_text(report)
    assert "RIP-G1  app/od\\u{202e}d.py:1 " in text
    for output in (text, render_json(report)):
        assert "\u202e" not in output and "CODE_TEXT" not in output


# --- did not run, could not read ----------------------------------------------------------


def test_too_many_files(stage: Stage, edit: Edit, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(removed_names, "MAX_FILES", 3)
    stage(PYTHON | {f"app/x{n}.py": "count = 1\n" for n in range(3)})

    report = edit({TOKENS: KEPT})

    assert report.not_run == (NotRun("removed names", "more than 200 files mention a removed name"),)
    assert report.exit_code == 2


def test_a_failure_is_named_by_its_type_only(
    stage: Stage, edit: Edit, monkeypatch: pytest.MonkeyPatch
) -> None:
    def explode(*_: object, **__: object) -> list[str]:
        raise ValueError("CODE_TEXT")

    stage(PYTHON)
    monkeypatch.setattr(removed_names, "grep_index", explode)

    report = edit({TOKENS: KEPT})

    assert report.not_run == (NotRun("removed names", "ValueError"),)
    assert report.exit_code == 2


def test_without_the_parser_python_is_still_checked(
    stage: Stage, edit: Edit, monkeypatch: pytest.MonkeyPatch
) -> None:
    stage(PYTHON | TYPESCRIPT)
    monkeypatch.setitem(sys.modules, "tree_sitter", None)

    report = edit({TOKENS: KEPT, LIB: TS_KEPT})

    assert report.not_run == (
        NotRun("removed names in TypeScript", "the parser could not load"),
    )
    assert [i.finding.path for i in report.findings if i.finding.check_id == "RIP-G1"] == [SERVICE]


def test_files_that_could_not_be_read_are_named(stage: Stage, edit: Edit) -> None:
    broken = "from app.tokens import count\nprint 'old'\n"
    stage(PYTHON | {"app/old.py": broken, "app/was.py": "def gone(): ...\nprint 'x'\n"})

    report = edit({TOKENS: KEPT, "app/was.py": "print('x')\n"})

    assert [item[0] for item in found(report)] == [SERVICE]
    reason = "syntax this Python cannot read"
    assert [(item.path, item.what) for item in report.names_not_compared] == [
        ("app/old.py", reason),
        ("app/was.py", f"the version before this change: {reason}"),
    ]
    assert "Not checked for removed names, because RIP could not read it:\n  app/old.py  " in (
        render_text(report)
    )
    assert json.loads(render_json(report))["names_not_compared"][0]["path"] == "app/old.py"
    assert report.exit_code == 0


def test_a_file_that_became_a_link_is_named(repo: Path, stage: Stage, edit: Edit) -> None:
    stage(PYTHON)
    commit(repo)
    stage_entry(repo, "120000", TOKENS, "x.py")

    assert [(i.path, i.what) for i in review(repo).names_not_compared] == [(TOKENS, "a link")]


def test_it_runs_beside_the_import_rules(stage: Stage, edit: Edit) -> None:
    stage(PYTHON | {RULES: rule(files=("app/service.py",), cannot_import=("app/tokens.py",))})

    report = edit({TOKENS: KEPT, SERVICE: PYTHON[SERVICE] + "from app.tokens import keep\n"})

    assert [i.finding.check_id for i in report.findings] == ["RIP-B1", "RIP-G1"]


# --- grep_index ---------------------------------------------------------------------------


def test_grep_finds_whole_words_in_staged_source_files(repo: Path, stage: Stage) -> None:
    stage(
        {
            "a.py": "count\n", "b.TSX": "x.count()\n", "c.py": "counts\n", "d.md": "count\n",
            "e.js": "$store\n", "ö [x].mts": "count\n", "f.py": "a\nb*\n",
        }
    )  # fmt: skip
    (Path(repo) / "g.py").write_text("count\n", encoding="utf-8")

    assert grep_index(repo, ["count"]).paths == ["a.py", "b.TSX", "ö [x].mts"]
    assert grep_index(repo, ["$store", "count"], leave_out=["a.py"]).paths == ["b.TSX", "e.js", "ö [x].mts"]
    assert grep_index(repo, ["missing"]).paths == []
    assert grep_index(repo, []).paths == []


def test_grep_is_split_into_commands_that_fit(
    repo: Path, stage: Stage, monkeypatch: pytest.MonkeyPatch
) -> None:
    stage({"a.py": "w1\n", "b.py": "w8999\n"})
    calls = _git_calls(monkeypatch)

    assert grep_index(repo, [f"w{n}" for n in range(9000)]).paths == ["a.py", "b.py"]

    assert len(calls) > 2
    assert all(sum(len(item) + 1 for item in args) < 21_000 for args, _ in calls)


def test_grep_failing_is_an_error(tmp_path: Path) -> None:
    with pytest.raises(review_git.GitError):
        grep_index(tmp_path, ["count"])


def test_many_removed_names_are_quick(stage: Stage, edit: Edit) -> None:
    names = [f"name_{n}" for n in range(3000)]
    stage(PYTHON | {TOKENS: "".join(f"{name} = 1\n" for name in names)})
    started = time.perf_counter()

    report = edit({TOKENS: "x = 1\n", SERVICE: "from app.tokens import name_7\n"})

    assert [item[0] for item in found(report)] == [SERVICE]
    assert time.perf_counter() - started < 15
