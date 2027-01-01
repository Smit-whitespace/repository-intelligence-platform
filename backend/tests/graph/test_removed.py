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


@pytest.mark.parametrize(
    "text",
    [
        "globals()['run'] = 1\n",
        "for name in ('run', 'b'):\n    globals()[name] = 1\n",
        "globals().update({'run': 1})\n",
        "globals().setdefault('run', 1)\n",
        "names = globals()\nnames['run'] = 1\n",
        "names = globals()\nnames |= {'run': 1}\n",
        "def fill():\n    globals()['run'] = 1\nfill()\n",
        "vars()['run'] = 1\n",
        "locals()['run'] = 1\n",
        "import sys\nvars(sys.modules[__name__])['run'] = 1\n",
        "import sys\nsetattr(sys.modules[__name__], 'run', 1)\n",
        "import sys\nthis = sys.modules[__name__]\nsetattr(this, 'run', 1)\n",
        "import sys\nthis = sys.modules[__name__]\nthis.run = 1\n",
        "import sys\nsys.modules[__name__].__dict__.update(run=1)\n",
        "import sys\nsys.modules[__name__] = object()\n",
        "def fill(key):\n    globals()[key] = 1\n",
        "def fill(more):\n    globals().update(more)\n",
        "def fill(more):\n    globals().update({'a': 1, **more})\n",
        "def fill(more):\n    globals().update(a=1, **more)\n",
        "import sys\nthis = sys.modules[__name__]\ndef fill(key):\n    setattr(this, key, 1)\n",
        "def fill(key):\n    d = globals()\n    def inner():\n        d[key] = 1\n",
        "def fill(key):\n    global d\n    d = globals()\ndef other(key):\n    d[key] = 1\n",
        "from sys import modules\nmodules[__name__] = object()\n",
        "exec('run = 1')\n",
        "def fill():\n    exec('run = 1', globals())\nfill()\n",
    ],
)
def test_names_that_a_file_makes_when_it_runs(text: str) -> None:
    assert names(python("def run(): ...\n"), python(text)) == []
    assert dropped_names(python("from app.b import run\n"), python(text)) == frozenset()


@pytest.mark.parametrize(
    "text",
    [
        "x = globals()['other']\nprint(globals().get('other'))\n",
        "import sys\nx = getattr(sys.modules[__name__], 'other')\n",
        "import sys\nsys.modules['other'] = object()\n",
        "def load(thing):\n    vars(thing)['run'] = 1\n    setattr(thing, 'run', 1)\n",
        "def load():\n    vars()['run'] = 1\n    exec('run = 1')\n",
        "names = {}\nnames['run'] = 1\nnames.update(run=1)\n",
        "import re\nx = re.exec('run = 1')\n",
        # Fixed names, and none of them is the one that went.
        "def load():\n    globals()['_cache'] = 1\n",
        "globals().setdefault('_cache', 1)\nglobals().update(a=1)\n",
        "globals().update({'a': 1})\nnames = globals()\nnames |= {'b': 1}\n",
        "import sys\nthis = sys.modules[__name__]\nthis.a = 1\nsetattr(this, 'b', 1)\n",
        # Another variable of the same name.
        "def f():\n    d = globals()\n    return d\ndef g(k):\n    d = {}\n    d[k] = 1\n",
        "d = globals()\ndef g(k, d):\n    d[k] = 1\n",
        "d = globals()\ndef g(k):\n    d = {}\n    d[k] = 1\n",
        "class A:\n    d = globals()\n    def f(self, d, k):\n        d[k] = 1\n",
    ],
)
def test_code_that_looks_like_it_and_makes_no_name(text: str) -> None:
    assert names(python("def run(): ...\n"), python(text)) == ["run"]


@pytest.mark.parametrize(
    "text",
    [
        "module.exports = { run };\n",
        "module.exports.run = 1;\n",
        "exports.run = () => 1;\n",
        'exports["run"] = 1;\n',
        "const a = (module.exports = {});\n",
        "Object.defineProperty(exports, 'run', { value: 1 });\n",
        "Object.assign(module.exports, { run: 1 });\n",
        "const a = 1;\nexport = a;\n",
        "namespace N { export const run = 1 }\nexport = N;\n",
        "if (process.env.X) {\n  exports.run = 1;\n}\n",
        "Object.defineProperties(exports, { run: { value: 1 } });\n",
        "declare const module: any;\nmodule.exports = { run: 1 };\n",
        "const exports = module.exports;\nexports.run = 1;\n",
        "function f(exports: any) {}\nexports.run = 1;\n",
        "(function (exports) { exports.run = 1; })(exports);\n",
        "(function (root) { root.run = 1; })(module.exports);\n",
        "(function (global, factory) {\n"
        "  typeof exports === 'object' ? factory(exports) : factory(global.lib = {});\n"
        "}(this, function (exports) { exports.run = 1; }));\n",
        "define(['require', 'exports'], function (require, exports) { exports.run = 1; });\n",
        "define('name', ['exports'], function (e) { e.run = 1; });\n",
        '__exportStar(require("./a"), exports);\n',
        "_.extend(exports, { run: 1 });\n",
        "Reflect.defineProperty(exports, 'run', {});\n",
        "fill(exports as any);\n",
        "module['exports'] = { run: 1 };\n",
        "(exports as any).run = 1;\n",
    ],
)
def test_exports_that_are_not_written_as_exports(text: str) -> None:
    old = typescript("export function run() {}\nexport default 1;\n")

    assert names(old, typescript(text)) == []
    assert dropped_names(typescript('export { run } from "./b";\n'), typescript(text)) == (
        frozenset()
    )


@pytest.mark.parametrize(
    "text",
    [
        "// module.exports = { run };\nexport const other = 1;\n",
        'export const other = "exports.run = 1";\n',
        "const a = module.exports;\nconsole.log(exports.run);\n",
        "const page = { exports: 1 };\npage.exports = 2;\n",
        "function f() {\n  const exports: any = {};\n  exports.a = 1;\n}\n",
        "function f() {\n  const exports = {};\n  return () => { exports.a = 1; };\n}\n",
        "function f(exports: any) {\n  exports.a = 1;\n}\n",
        "const f = exports => { exports.a = 1; };\n",
        "const f = ({ a: exports = {} }) => { exports.a = 1; };\n",
        "class A {\n  f(module: any) { module.exports = 1; }\n}\n",
        "const { exports } = pkg;\nexports.a = 1;\n",
        'import { exports } from "pkg";\nexports.a = 1;\n',
        'import * as exports from "pkg";\nObject.assign(exports, {});\n',
        "for (const exports of all) {\n  exports.a = 1;\n}\n",
        "try {\n} catch (exports) {\n  exports.a = 1;\n}\n",
        "function f(exports: any) {\n  show(exports);\n  _.extend(exports, {});\n}\n",
        "function f(module: any) {\n  module['exports'] = 1;\n  show(module.exports);\n}\n",
        "function f(exports: any) {\n  (exports as any).a = 1;\n}\n",
        "show(page.exports);\nshow('exports');\ndefine(['require'], f);\nshow(['exports']);\n",
        "function define(names: string[]) {}\ndefine(['exports']);\n",
    ],
)
def test_text_that_only_says_exports(text: str) -> None:
    assert names(typescript("export function run() {}\n"), typescript(text)) == ["run"]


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


@pytest.mark.parametrize(
    "call",
    [
        'import_module("run.fast")',
        '__import__("run.fast")',
        'patch("run.fast.x")',
    ],
)
def test_a_module_named_in_a_call_is_no_name_of_the_file(call: str) -> None:
    assert names(python(OLD), python(OLD.replace("def run(): ...", call))) == ["run"]
    assert dropped_names(python(call), python("")) == frozenset()


def test_a_name_that_is_loaded_and_bound_is_still_there() -> None:
    new = OLD.replace("def run(): ...", "for run in import_module('run.fast').all: ...")

    assert names(python(OLD), python(new)) == []
