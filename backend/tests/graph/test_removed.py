"""Tests for what a change takes away from a file."""

import subprocess
import sys
from dataclasses import replace
from pathlib import Path

import pytest

from app.graph.python_reader import read_python
from app.graph.removed import (
    dropped_names,
    lost_names,
    removed_definitions,
)
from app.graph.syntax import FileSyntax
from app.graph.typescript_reader import read_typescript

BACKEND = Path(__file__).parents[2]


def python(text: str) -> FileSyntax:
    return read_python("app/a.py", text)


def typescript(text: str) -> FileSyntax:
    return read_typescript("src/a.ts", text)


def names(old: FileSyntax, new: FileSyntax | None) -> list[str]:
    return [item.qualified_name for item in removed_definitions(old, new)]


OLD = """
LIMIT = 3

def run(): ...

def _helper(): ...

class Service:
    class Options: ...
    def chat(self): ...
    def stop(self): ...
"""


def test_a_file_that_is_gone_loses_all_its_top_level_names() -> None:
    assert names(python(OLD), None) == [
        "LIMIT",
        "run",
        "_helper",
        "Service",
    ]


@pytest.mark.parametrize(
    ("new", "removed"),
    [
        (OLD, []),
        (OLD.replace("def run(): ...", ""), ["run"]),
        (OLD.replace("def run(", "def go("), ["run"]),
        (OLD.replace("def run(): ...", "run = 1"), []),
        # Still offered through an import.
        (OLD.replace("def run(): ...", "from app.b import run"), []),
        (OLD.replace("def run(): ...", "from app.b import go as run"), []),
        (OLD.replace("def run(): ...", "import run"), []),
        (OLD.replace("def run(): ...", "import run.fast"), []),
        (OLD.replace("def run(): ...", "from app.b import *"), []),
        (
            OLD.replace("def run(): ...", "from app.b import run as go"),
            ["run"],
        ),
        # That name is only there inside the function.
        (
            OLD.replace(
                "def run(): ...",
                "def go():\n    from app.b import run",
            ),
            ["run"],
        ),
        # ``import *`` leaves private names out.
        (OLD.replace("def _helper(): ...", "from app.b import *"), ["_helper"]),
        # The file answers for any name itself.
        (
            OLD.replace("def run(): ...", "def __getattr__(name): ..."),
            [],
        ),
        (
            OLD.replace("def run(): ...", "from app.b import __getattr__"),
            [],
        ),
        # Bound in another way.
        (OLD.replace("def run(): ...", "for run in range(3): ..."), []),
        (OLD.replace("def run(): ...", "while x:\n    def run(): ..."), []),
        (OLD.replace("def run(): ...", "with x as (run, b): ..."), []),
        (OLD.replace("def run(): ...", "print(run := 1)"), []),
        (OLD.replace("def run(): ...", "[run := y for y in z]"), []),
        (
            OLD.replace("def run(): ...", "def go():\n    global run\n    run = 1"),
            [],
        ),
        (OLD.replace("def run(): ...", "def go():\n    run = 1"), ["run"]),
        (OLD.replace("    def stop(self): ...", ""), ["Service.stop"]),
        (OLD.replace("class Options: ...", ""), ["Service.Options"]),
        (OLD.replace("class Service", "class Chat"), ["Service"]),
        # The name is there, but what became of the methods isn't known.
        (OLD[: OLD.index("class")] + "from app.b import Service", []),
        (OLD[: OLD.index("class")] + "Service = make()", []),
    ],
)
def test_what_a_python_file_loses(new: str, removed: list[str]) -> None:
    assert names(python(OLD), python(new)) == removed


def test_a_name_defined_several_times_counts_once() -> None:
    old = python(
        "if x:\n    def run(): ...\nelse:\n    def run(a): ...\n",
    )

    assert names(old, None) == ["run"]
    assert names(old, python("def run(): ...")) == []


def test_nothing_is_removed_from_a_file_that_is_partly_read() -> None:
    new = replace(python(""), partly_read=True)

    assert names(python(OLD), new) == []


@pytest.mark.parametrize(
    ("old", "new", "removed"),
    [
        ("export function run() {}", "", ["run"]),
        ("export function run() {}", "function run() {}", ["run"]),
        ("function run() {}", "", []),
        ("export const run = 1;", "const go = 1; export { go as run };", []),
        ("export const run = 1;", 'export { run } from "./b";', []),
        ("export const run = 1;", 'export { go as run } from "./b";', []),
        ("export const run = 1;", 'export { run as go } from "./b";', ["run"]),
        ("export const run = 1;", 'export * from "./b";', []),
        ("export const run = 1;", 'export * as b from "./b";', ["run"]),
        ("export const run = 1;", 'import { run } from "./b";', ["run"]),
        (
            "export const run = 1;",
            'import { run } from "./b"; export { run };',
            [],
        ),
        # ``export *`` never passes on the default export.
        ("export default class App {}", 'export * from "./b";', ["App"]),
        ("export default class App {}", "export default () => 1;", []),
        (
            "export class Api { get() {} put() {} }",
            "export class Api { get() {} }",
            ["Api.put"],
        ),
        ("class Api { get() {} }", "class Api {}", []),
    ],
)
def test_what_a_typescript_file_loses(
    old: str,
    new: str,
    removed: list[str],
) -> None:
    assert names(typescript(old), typescript(new)) == removed


def test_a_typescript_file_that_is_gone() -> None:
    old = typescript("export const run = 1; const hidden = 2;")

    assert names(old, None) == ["run"]


def test_the_names_that_others_import_it_by() -> None:
    old = typescript(
        "const run = 1; export { run, run as go }; export default run;",
    )
    [run] = removed_definitions(old, None)

    assert lost_names(old, None, run) == ("run", "go", "default")
    assert lost_names(
        old,
        typescript("export const go = 1;"),
        run,
    ) == ("run", "default")

    [limit, *_] = python(OLD).definitions

    assert lost_names(python(OLD), None, limit) == ("LIMIT",)


@pytest.mark.parametrize(
    ("old", "new", "names"),
    [
        ("from app.b import x, y as z\nimport os.path", "", {"x", "z", "os"}),
        ("from app.b import x", "from app.c import x", set()),
        ("from app.b import x", "def x(): ...", set()),
        ("from app.b import x", "from app.c import *", set()),
        ("from app.b import *", "", {"*"}),
        ("from app.b import *", "from app.b import *", set()),
        # Only the function had it.
        ("def f():\n    from app.b import x", "", set()),
        # ``removed_definitions`` tells of that.
        ("def x(): ...", "", set()),
        # An import and a definition, as with ``except ImportError``.
        ("from app.b import x\ndef x(): ...", "", {"x"}),
    ],
)
def test_names_a_python_file_no_longer_passes_on(
    old: str,
    new: str,
    names: set[str],
) -> None:
    assert dropped_names(python(old), python(new)) == names


@pytest.mark.parametrize(
    ("old", "new", "names"),
    [
        ('export { x, y as z } from "./b";', "", {"x", "z"}),
        ('export * as n from "./b";', "", {"n"}),
        ('export * from "./b";', "", {"*"}),
        ('import { x } from "./b"; export { x as y };', "", {"y"}),
        ('import { x } from "./b";', "", set()),
        ('export { x } from "./b";', "export const x = 1;", set()),
        ("export const x = 1;", "", set()),
    ],
)
def test_names_a_typescript_file_no_longer_passes_on(
    old: str,
    new: str,
    names: set[str],
) -> None:
    assert dropped_names(typescript(old), typescript(new)) == names


def test_names_passed_on_by_a_file_that_is_gone_or_partly_read() -> None:
    old = python("from app.b import x")

    assert dropped_names(old, None) == {"x"}
    assert dropped_names(old, replace(python(""), partly_read=True)) == set()


def test_the_commit_hook_can_load_it() -> None:
    code = (
        "import sys, app.graph.removed\n"
        "heavy = {'pydantic', 'pathspec', 'tree_sitter'}\n"
        "print(sorted(heavy & set(sys.modules)))\n"
    )
    result = subprocess.run(
        [sys.executable, "-c", code],
        cwd=BACKEND,
        capture_output=True,
        text=True,
        check=True,
    )

    assert result.stdout.strip() == "[]"
