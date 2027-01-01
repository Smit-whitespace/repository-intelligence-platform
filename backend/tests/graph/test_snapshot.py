"""Tests for joining the files of a project into one graph."""

import subprocess
import sys
import time
from dataclasses import replace
from pathlib import Path

import pytest

from app.graph import python_reader, typescript_reader
from app.graph import snapshot as snapshot_module
from app.graph.python_terms import PythonFile
from app.graph.python_uses import PYTHON
from app.graph.python_walk import read_python_file
from app.graph.resolver import NotFollowed
from app.graph.snapshot import (
    LANGUAGES,
    Readings,
    Snapshot,
    build_snapshot,
)

BACKEND = Path(__file__).parents[2]

FILES = {
    "app/a.py": "def run(): ...\n",
    "app/b.py": "from app.a import run\n\nrun()\nrun()\n",
    "app/z.py": "from app import a\n\na.run()\n",
    "tests/test_a.py": "from app.a import run\n\ndef test_run(): run()\n",
    "tests/test_b.py": "import app.b\n",
}


@pytest.fixture
def parsed(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Every text that is parsed during the test."""

    texts: list[str] = []
    parse = python_reader.ast.parse

    def counted(text: str, *args: object, **options: object) -> object:
        texts.append(text)

        return parse(text, *args, **options)  # type: ignore[call-overload]

    monkeypatch.setattr(python_reader.ast, "parse", counted)

    return texts


def test_uses_are_sorted_with_tests_last() -> None:
    snapshot = build_snapshot(FILES, Readings())

    assert [
        (use.path, use.line) for use in snapshot.uses_of(("app/a.py", "run"))
    ] == [
        ("app/b.py", 1),
        ("app/b.py", 3),
        ("app/b.py", 4),
        ("app/z.py", 3),
        ("tests/test_a.py", 1),
        ("tests/test_a.py", 3),
    ]
    assert [use.line for use in snapshot.uses_in("app/b.py")] == [1, 3, 4]
    assert snapshot.uses_of(("app/a.py", "missing")) == ()
    assert snapshot.uses_in("missing.py") == ()


def test_the_order_of_the_files_does_not_matter() -> None:
    forwards = build_snapshot(FILES, Readings())
    backwards = build_snapshot(dict(reversed(FILES.items())), Readings())

    for path in FILES:
        assert forwards.uses_in(path) == backwards.uses_in(path)


def test_tests_that_import_a_file() -> None:
    snapshot = build_snapshot(FILES, Readings())

    assert snapshot.tests_importing(["app/a.py"]) == ("tests/test_a.py",)
    assert snapshot.tests_importing(["app/a.py", "app/b.py"]) == (
        "tests/test_a.py",
        "tests/test_b.py",
    )
    assert snapshot.tests_importing(["app/z.py"]) == ()


def test_what_could_not_be_read_or_followed_is_named() -> None:
    snapshot = build_snapshot(
        {
            "app/a.py": "from app.gone import x\n",
            "app/bad.py": "def (:\n",
        },
        Readings(),
    )

    assert snapshot.not_followed == (
        NotFollowed("app/a.py", 1, "from app.gone import x"),
        NotFollowed("app/bad.py", 1, "syntax this Python cannot read"),
    )
    assert snapshot.syntax("app/bad.py") is None
    assert snapshot.missing == 0


def test_extra_paths_can_be_imported_but_are_not_read() -> None:
    snapshot = build_snapshot(
        {"app/a.py": "from app.gone import x\nx()\n"},
        Readings(),
        extra_paths=["app/gone.py"],
    )

    assert snapshot.not_followed == ()
    assert snapshot.paths == {"app/a.py", "app/gone.py"}
    assert snapshot.syntax("app/gone.py") is None
    assert snapshot.missing == 0


def test_files_of_other_languages_are_paths_only() -> None:
    snapshot = build_snapshot(
        {"a.go": "x(", "a.py": "", "package.json": '{"a": 1}'},
        Readings(),
    )

    assert snapshot.paths == {"a.go", "a.py", "package.json"}
    assert snapshot.syntax("a.go") is None
    assert snapshot.syntax("package.json") is None
    assert (snapshot.missing, snapshot.not_followed) == (0, ())


def test_both_languages_are_in_one_graph() -> None:
    snapshot = build_snapshot(
        {
            "lib.py": "def run(): ...\nrun()\n",
            "lib.ts": "export function run() {}\n",
            "main.ts": 'import { run } from "./lib"\nrun()\n',
            "lost.ts": 'import "./gone"\n',
        },
        Readings(),
    )

    assert [use.path for use in snapshot.uses_of(("lib.py", "run"))] == [
        "lib.py",
    ]
    assert [use.line for use in snapshot.uses_of(("lib.ts", "run"))] == [1, 2]
    assert snapshot.not_followed == (NotFollowed("lost.ts", 1, '"./gone"'),)


def test_imports_of_files_that_are_no_code_are_not_listed() -> None:
    snapshot = build_snapshot(
        {
            "a.ts": "\n".join(
                f'import "./{name}"'
                for name in (
                    "gone.css",
                    "Logo.SVG",
                    "logo.svg?react",
                    "font.woff2",
                    "data.json",
                    "gone",
                    "gone.js",
                    "user.service",
                    "routes.gen",
                    "work.ts?worker",
                )
            ),
        },
        Readings(),
    )

    assert [item.what for item in snapshot.not_followed] == [
        '"./gone"',
        '"./gone.js"',
        '"./user.service"',
        '"./routes.gen"',
        '"./work.ts?worker"',
    ]


def test_a_python_module_is_never_a_data_file() -> None:
    snapshot = build_snapshot(
        {"app/__init__.py": "", "app/a.py": "import app.json\n"},
        Readings(),
    )

    assert [item.path for item in snapshot.not_followed] == ["app/a.py"]


def test_styles_that_are_code_here_are_listed() -> None:
    snapshot = build_snapshot(
        {"a.ts": 'import "./gone.css"\n', "b.css.ts": "\n"},
        Readings(),
    )

    assert snapshot.not_followed == (
        NotFollowed("a.ts", 1, '"./gone.css"'),
    )


def test_problems_of_the_configuration_are_listed() -> None:
    snapshot = build_snapshot(
        {
            "tsconfig.json": '{\n "extends": "./config/base.json"\n}\n',
            "web/tsconfig.json": "{ nonsense",
            "a.ts": "",
        },
        Readings(),
    )

    assert [(item.path, item.line) for item in snapshot.not_followed] == [
        ("tsconfig.json", 2),
        ("web/tsconfig.json", 1),
    ]
    assert "config/base.json" in snapshot.not_followed[0].what


def test_a_typescript_text_is_parsed_once(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    texts: list[str] = []
    parse = typescript_reader.syntax_tree

    def counted(path: str, text: str) -> object:
        texts.append(text)

        return parse(path, text)

    monkeypatch.setattr("app.graph.typescript_file.syntax_tree", counted)
    monkeypatch.setattr(typescript_reader, "syntax_tree", counted)

    readings = Readings()
    files = {"a.ts": "export const a = 1", "b.ts": 'import "./a"'}

    for _ in range(2):
        build_snapshot(files, readings)

    assert sorted(texts) == sorted(files.values())


def test_without_the_parser_only_typescript_is_not_read(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    files = FILES | {"web/a.ts": "export const a = 1", "web/b.jsx": ""}
    readings = Readings()

    with monkeypatch.context() as patch:
        # What Python does when a package is not installed.
        patch.setitem(sys.modules, "tree_sitter_typescript", None)
        without = build_snapshot(files, readings)

    assert without.not_read == ("web/a.ts", "web/b.jsx")
    assert without.syntax("web/a.ts") is None
    assert without.missing == 0
    assert len(without.uses_of(("app/a.py", "run"))) == 6

    # It is not remembered: the parser may be there the next time.
    assert build_snapshot(files, readings).not_read == ()


def test_an_empty_project() -> None:
    snapshot = build_snapshot({}, Readings())

    assert snapshot.paths == frozenset()
    assert snapshot.missing == 0


def test_each_text_is_parsed_once(parsed: list[str]) -> None:
    readings = Readings()
    build_snapshot(FILES, readings)

    assert sorted(parsed) == sorted(FILES.values())

    parsed.clear()
    changed = FILES | {"app/a.py": "def run(x): ...\n"}
    snapshot = build_snapshot(changed, readings)

    assert parsed == ["def run(x): ...\n"]

    syntax = snapshot.syntax("app/a.py")

    assert syntax is not None
    assert syntax.definitions[0].parameters != ()


def test_a_file_that_cannot_be_read_is_remembered(parsed: list[str]) -> None:
    readings = Readings()

    for _ in range(2):
        snapshot = build_snapshot({"a.py": "def (:"}, readings)

        assert len(snapshot.not_followed) == 1

    assert len(parsed) == 1


def test_readings_forget_the_oldest(parsed: list[str]) -> None:
    readings = Readings(limit=2)

    for path in ("a.py", "b.py", "a.py", "c.py", "a.py", "b.py"):
        build_snapshot({path: f"# {path}"}, readings)

    assert parsed == ["# a.py", "# b.py", "# c.py", "# b.py"]


def test_past_the_deadline_only_kept_readings_are_used() -> None:
    readings = Readings()
    known = {path: FILES[path] for path in ("app/a.py", "app/b.py")}
    build_snapshot(known, readings)

    snapshot = build_snapshot(
        FILES,
        readings,
        deadline=time.monotonic() - 1,
    )

    # The rest was not read, and there was no time to join these two.
    assert snapshot.syntax("app/a.py") is not None
    assert snapshot.syntax("app/z.py") is None
    assert snapshot.missing == 5
    assert build_snapshot(FILES, readings).missing == 0


def test_an_old_snapshot_does_not_change() -> None:
    readings = Readings()
    old = build_snapshot(FILES, readings)
    before = old.uses_of(("app/a.py", "run"))
    build_snapshot({"app/a.py": FILES["app/a.py"]}, readings)

    assert old.uses_of(("app/a.py", "run")) == before


def test_building_loads_nothing_heavy() -> None:
    """``rip review --staged --impact`` builds one."""

    code = (
        "import sys\n"
        "from app.graph.snapshot import Readings, build_snapshot\n"
        "import app.graph.service, app.graph.wording\n"
        "build_snapshot({'a.py': 'x = 1'}, Readings())\n"
        "heavy = {'pydantic', 'pathspec', 'chromadb', 'fastapi',"
        " 'ollama', 'tiktoken', 'tree_sitter'}\n"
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


def test_a_snapshot_does_not_print_the_whole_project() -> None:
    snapshot: Snapshot = build_snapshot(FILES, Readings())

    assert "FileSyntax" not in repr(snapshot)


def test_suffixes_are_compared_without_case() -> None:
    snapshot = build_snapshot(
        {"A.PY": "def f(): ...", "b.Py": "def g(): ...\ng()"},
        Readings(),
    )

    assert snapshot.syntax("A.PY") is not None
    assert [use.line for use in snapshot.uses_of(("b.Py", "g"))] == [2]


def test_files_that_were_not_read_are_named_and_can_be_imported() -> None:
    snapshot = build_snapshot(
        {"a.py": "import big\nimport gone"},
        Readings(),
        not_read=["z.py", "big.py"],
    )

    assert snapshot.not_read == ("big.py", "z.py")
    assert snapshot.paths == {"a.py", "big.py", "z.py"}
    assert snapshot.missing == 0


def overridden(count: int, calls: int) -> dict[str, str]:
    """A base class, ``count`` overrides, and calls through the base."""

    classes = "".join(
        f"class C{number}(Base):\n    def go(self): ...\n"
        for number in range(count)
    )

    return {
        "base.py": "class Base:\n    def go(self): ...\n",
        "below.py": f"from base import Base\n{classes}",
        "main.py": "from base import Base\ndef run(base: Base):\n"
        + "    base.go()\n" * calls,
    }


def test_uses_through_overrides_agree_both_ways() -> None:
    files = {
        "a.py": """\
class A:
    def go(self): ...
class B(A):
    def go(self): ...
class C(B):
    def other(self): ...
class D(C):
    def go(self): ...
class E(A):
    def go(self): ...
""",
        "main.py": """\
from a import A, B, C, D, E
def f(a: A, b: B, c: C, d: D, e: E):
    a.go()
    b.go()
    c.go()
    d.go()
    e.go()
    A.go(a)
""",
    }
    snapshot = build_snapshot(files, Readings())
    methods = [("a.py", f"{name}.go") for name in "ABDE"]

    assert {
        method[1]: [
            (use.line, use.through) for use in snapshot.uses_of(method)
        ]
        for method in methods
    } == {
        "A.go": [(3, None), (4, "A"), (5, "A"), (6, "A"), (7, "A"), (8, None)],
        "B.go": [(3, "A"), (4, None), (5, None), (6, "B")],
        "D.go": [(3, "A"), (4, "B"), (5, "B"), (6, None)],
        "E.go": [(3, "A"), (7, None)],
    }
    assert {
        use for use in snapshot.uses_in("main.py") if use.kind == "call"
    } == {
        use
        for key in [*methods, *(("a.py", name) for name in "ABCDE")]
        for use in snapshot.uses_of(key)
        if use.kind == "call"
    }
    assert snapshot.related(("a.py", "D.go")) == (
        ("a.py", "A.go"),
        ("a.py", "B.go"),
    )


def test_many_overrides_do_not_multiply_the_work() -> None:
    files = overridden(1500, 1500)
    readings = Readings()

    for path, text in files.items():
        readings.read(path, text, LANGUAGES[0])

    start = time.monotonic()
    snapshot = build_snapshot(files, readings, deadline=start + 2)

    assert time.monotonic() - start < 2
    assert snapshot.missing == 0

    uses = snapshot.uses_of(("below.py", "C1499.go"))

    assert len(uses) == 1500
    assert {use.through for use in uses} == {"Base"}
    assert len(snapshot.related(("base.py", "Base.go"))) == 1500


def test_following_uses_stops_at_the_deadline() -> None:
    files = {
        "lib.py": "def f(): ...",
        "main.py": "from lib import f\n" + "f()\n" * 20_000,
    }
    readings = Readings()

    for path, text in files.items():
        readings.read(path, text, LANGUAGES[0])

    whole = build_snapshot(files, readings)
    part = build_snapshot(
        files,
        readings,
        deadline=time.monotonic() + 0.002,
    )

    assert whole.missing == 0
    assert part.missing > 0
    assert len(part.uses_in("main.py")) < len(whole.uses_in("main.py"))


def test_a_file_that_is_too_deep_costs_no_graph(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def too_deep(path: str, text: str) -> PythonFile:
        if path == "deep.py":
            raise RecursionError

        return read_python_file(path, text)

    monkeypatch.setattr(
        snapshot_module,
        "LANGUAGES",
        (replace(PYTHON, read=too_deep),),
    )
    snapshot = build_snapshot(FILES | {"deep.py": "x = 1\n"}, Readings())

    assert snapshot.not_followed == (
        NotFollowed("deep.py", 1, "this file is too deeply nested to read"),
    )
    assert len(snapshot.uses_of(("app/a.py", "run"))) == 6
