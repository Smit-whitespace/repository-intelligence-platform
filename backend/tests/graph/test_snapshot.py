"""Tests for joining the files of a project into one graph."""

import subprocess
import sys
import time
from pathlib import Path

import pytest

from app.graph import python_reader
from app.graph.resolver import NotFollowed
from app.graph.snapshot import Readings, Snapshot, build_snapshot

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
    snapshot = build_snapshot({"a.ts": "x(", "a.py": ""}, Readings())

    assert snapshot.paths == {"a.ts", "a.py"}
    assert snapshot.syntax("a.ts") is None
    assert (snapshot.missing, snapshot.not_followed) == (0, ())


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
