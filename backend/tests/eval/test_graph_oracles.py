"""A small fixed project, measured with the real mypy and TypeScript.

TypeScript runs only where node and ``frontend/node_modules`` are. The
variable ``RIP_NODE_MODULES`` names another folder, for a worktree without.
"""

import os
import shutil
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from app.graph.snapshot import Readings, build_snapshot
from eval.graph import __main__ as command
from eval.graph import python_oracle
from eval.graph.compare import (
    PYTHON,
    TYPESCRIPT,
    Answer,
    Comparison,
    Listed,
    ToolMissing,
    compare,
    listed_uses,
)

NODE_MODULES = Path(
    os.environ.get("RIP_NODE_MODULES")
    or Path(__file__).resolve().parents[3] / "frontend" / "node_modules"
)
needs_typescript = pytest.mark.skipif(
    shutil.which("node") is None or not (NODE_MODULES / "typescript" / "package.json").is_file(),
    reason="node or typescript is not installed",
)

PROJECT = {
    "shop.py": """\
from dataclasses import dataclass
from typing import Protocol

LIMIT = 3

class Port(Protocol):
    def send(self) -> None: ...

class Shop:
    name = "a"
    def __init__(self) -> None: ...
    def open(self) -> None: ...
    def close(self) -> None: ...

@dataclass
class Item:
    size: int

def run(port: Port, shop: Shop) -> None:
    port.send()
    shop.open()
    print(shop.name, LIMIT)
""",
    "user.py": """\
from typing import Callable
from shop import Item, Shop, run

def make():
    return Shop()

def known() -> None:
    def inner() -> None: ...
    inner()
    run(None, Shop())
    print(Item(1).size)
    call: Callable[[Shop], None] = lambda shop: shop.close()
    call(Shop())

def untyped(shop):
    shop.open()
    shop.close()
    shop.else_where()

make().open()
""",
    "a.ts": """\
export interface Props { title: string; close(): void }
export enum Color { Red }
export class Shop {
  size = 1;
  constructor() {}
  open() {}
  shut() {}
}
export function run(props: Props, shop: Shop) {
  props.close();
  shop.open();
  return [props.title, Color.Red, shop.size];
}
export const LIMIT = 3;
export const api = { get: () => 1 };
export class Box<T> { put(item: T): T { return item; } }
export interface Held<T> { item: T }
""",
    "b.ts": """\
import { LIMIT, Shop, api, run } from "./a";
function made() { return new Shop(); }
export function untyped(shop: any) {
  function inner() {}
  inner();
  shop.open();
  shop.elsewhere();
  made().shut();
  return [LIMIT, api.get(), run];
}
""",
}


def _measured(
    folder: Path, language: str, project: dict[str, str] = PROJECT
) -> tuple[Listed, Answer, Comparison]:
    for name, text in project.items():
        (folder / name).write_text(text, encoding="utf-8")

    chosen = PYTHON if language == "Python" else TYPESCRIPT
    listed = listed_uses(build_snapshot(project, Readings()), chosen)
    answer = command.ask_oracle(chosen, listed, folder, NODE_MODULES)

    return listed, answer, compare(chosen, listed, answer)


def _counts(result: Comparison) -> dict[str, tuple[int, int, int]]:
    return {
        item.row.name: (item.score.listed, item.score.expected, item.score.both)
        for item in result.rows
        if item.score.listed or item.score.expected
    }


def _names(places: tuple[tuple[tuple[str, str], str, int], ...]) -> list[tuple[str, int]]:
    return [(target[1], line) for target, _, line in places]


def test_python(tmp_path: Path) -> None:
    listed, answer, result = _measured(tmp_path, "Python")

    assert result.wrong == ()
    assert _names(result.missed) == [("Shop.close", 12)]  # a lambda's parameter
    assert _counts(result) == {
        "All uses": (12, 13, 12),
        "Functions": (2, 2, 2),
        "Classes": (4, 4, 4),
        "Constructors": (3, 3, 3),
        "Public methods outside tests": (1, 2, 1),
        "Methods outside tests": (2, 3, 2),
        "Interface methods": (1, 1, 1),
        "All methods": (2, 3, 2),
        "Other top-level names": (1, 1, 1),
    }
    assert result.left_out == {"field": 2, "generated constructor": 1, "local definition": 1}
    # shop.open, shop.close, shop.else_where and make().open
    assert (result.unknown, result.unknown_methods) == (4, 3)

    forgotten = {("shop.py", "run"), ("shop.py", "Shop.open")}
    planted = (("shop.py", "Shop.close"), "user.py", 1)
    changed = replace(
        listed,
        definitions={
            key: kind for key, kind in listed.definitions.items() if key not in forgotten
        },
        places=frozenset({place for place in listed.places if place[0] not in forgotten})
        | {planted},
    )
    result = compare(PYTHON, changed, answer)

    assert result.wrong == (planted,)
    assert _names(result.missed) == [("Shop.open", 21), ("run", 10), ("Shop.close", 12)]
    assert _counts(result)["Functions"] == (1, 2, 1)
    assert result.not_defined == 2


@needs_typescript
def test_typescript(tmp_path: Path) -> None:
    listed, answer, result = _measured(tmp_path, "TypeScript")

    assert result.wrong == ()
    assert _names(result.missed) == [("Shop.shut", 8)]  # what a function returned
    assert _counts(result) == {
        "All uses": (15, 16, 15),
        "Top-level names": (12, 12, 12),
        "Functions": (3, 3, 3),
        "Classes": (3, 3, 3),
        "Constructors": (1, 1, 1),
        "Methods": (1, 2, 1),
        "Interface methods": (0, 1, 0),
        "Fields and members of objects": (1, 1, 1),
    }
    assert result.left_out == {
        "called interface member": 1,
        "enum member": 1,
        "field": 1,
        "interface field": 1,
        "local definition": 1,
    }
    assert (result.unknown, result.unknown_methods) == (2, 1)

    forgotten = ("a.ts", "LIMIT")
    changed = replace(
        listed,
        definitions={key: kind for key, kind in listed.definitions.items() if key != forgotten},
        places=frozenset(place for place in listed.places if place[0] != forgotten),
    )
    result = compare(TYPESCRIPT, changed, answer)

    assert _names(result.missed) == [("LIMIT", 1), ("Shop.shut", 8), ("LIMIT", 9)]
    assert _counts(result)["Top-level names"] == (10, 12, 10)


def test_mypy_that_breaks_off_is_said(
    tmp_path: Path, capfd: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / "typing.py").write_text("x = 1\n", encoding="utf-8")
    (tmp_path / "user.py").write_text("import typing\nprint(typing.x)\n", encoding="utf-8")

    assert command.main(["--root", str(tmp_path)]) == 2

    printed = capfd.readouterr()

    assert "Python: not measured: mypy stopped" in printed.out
    assert "TypeScript: no files" in printed.out
    assert printed.err == ""


def _without(listed: Listed, name: str) -> Listed:
    """As if the graph had not seen a class and its members."""

    def is_gone(key: tuple[str, str]) -> bool:
        return key[1] == name or key[1].startswith(f"{name}.")

    return replace(
        listed,
        definitions={key: kind for key, kind in listed.definitions.items() if not is_gone(key)},
        places=frozenset(place for place in listed.places if not is_gone(place[0])),
    )


def test_a_forgotten_python_class_named_only_in_annotations(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    project = {
        "shop.py": """\
class Shop:
    def open(self) -> None: ...

class Other:
    def go(self) -> None: ...
""",
        "user.py": """\
from shop import Other, Shop

def run(shop: Shop) -> None:
    shop.open()
    shop.open()

Other().go()
""",
    }
    listed, answer, whole = _measured(tmp_path, "Python", project)

    assert whole.missed == ()

    counts = _counts(compare(PYTHON, _without(listed, "Shop"), answer))

    assert counts["Public methods outside tests"] == (1, 3, 1)
    assert counts["Methods outside tests"] == (1, 3, 1)

    def forget(*args: Any) -> Listed:
        return _without(listed_uses(*args), "Shop")

    monkeypatch.setattr(command, "listed_uses", forget)

    assert command.main(["--root", str(tmp_path)]) == 1
    assert "33.33% (needs 90%)    MISSED" in capsys.readouterr().out


@needs_typescript
def test_a_forgotten_typescript_class_that_nothing_names(tmp_path: Path) -> None:
    project = {
        "a.ts": """\
export class Shop {
  open() {}
  both() { this.open(); this.open(); }
  again() { this.open(); }
}
export function run() {}
run();
""",
    }
    listed, answer, whole = _measured(tmp_path, "TypeScript", project)

    assert whole.missed == ()
    assert _counts(whole)["Methods"] == (2, 2, 2)

    counts = _counts(compare(TYPESCRIPT, _without(listed, "Shop"), answer))

    assert counts["Methods"] == (0, 2, 0)
    assert "Fields and members of objects" not in counts


@pytest.mark.parametrize("error", [SyntaxError, ValueError, RecursionError, MemoryError, OSError])
def test_a_file_that_python_cannot_parse_ends_only_python(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, error: type[Exception]
) -> None:
    def fail(*_: object) -> None:
        raise error("a line of the file")

    (tmp_path / "a.py").write_text("x = 1\n", encoding="utf-8")
    monkeypatch.setattr(python_oracle, "ast", SimpleNamespace(parse=fail))

    with pytest.raises(ToolMissing) as raised:
        python_oracle.python_answer(tmp_path, ["a.py"])

    assert str(raised.value) == f"a.py could not be parsed ({error.__name__})"


def test_an_unknown_encoding_is_said(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    text = "# coding: nonsense\ndef f() -> None: ...\nf()\n"
    (tmp_path / "a.py").write_text(text, encoding="utf-8")

    assert command.main(["--root", str(tmp_path)]) == 2

    printed = capsys.readouterr().out

    assert "Python: not measured: a.py could not be parsed (SyntaxError)" in printed
    assert "TypeScript: no files" in printed


def test_python_members_of_an_unknown_base_are_unknown(tmp_path: Path) -> None:
    project = {
        "a.py": """\
from missing import Base

class Real:
    def open(self) -> None: ...

class Sub(Base):
    def go(self) -> None:
        self.open()
        super().open()

class Below(Sub): ...

def run(sub: Sub, below: Below, real: Real) -> None:
    sub.open()
    below.open()
    below.go()
    real.open()
    Sub.open(sub)
""",
    }
    _, answer, result = _measured(tmp_path, "Python", project)

    assert sorted(answer.unknown) == [("a.py", line, "open") for line in (8, 9, 14, 15, 18)]
    assert result.missed == ()
    assert _counts(result)["All methods"] == (2, 2, 2)


@needs_typescript
def test_typescript_members_of_an_unknown_base_are_unknown(tmp_path: Path) -> None:
    project = {
        "a.ts": """\
import { Base } from "missing";
export class Real { open() {} }
export class Sub<T> extends Base {
  go() { this.open(); }
  up() { super.open(); }
}
export class Below extends Sub<string> {}
export function run(sub: Sub<string>, below: Below, real: Real, any: any) {
  sub.open();
  below?.open();
  below.go();
  real.open();
  const { open: a } = any;
  const { open: b } = sub;
  const { open } = below;
  const { open: c } = real;
  real.nothing();
}
""",
    }
    _, answer, result = _measured(tmp_path, "TypeScript", project)

    assert sorted(answer.unknown) == [
        ("a.ts", line, "open") for line in (4, 5, 9, 10, 13, 14, 15)
    ]
    assert (_counts(result)["Methods"][1], result.unknown_methods) == (3, 7)


def test_a_function_in_a_method_is_local(tmp_path: Path) -> None:
    project = {
        "a.py": """\
class Shop:
    def open(self) -> None: ...
    def run(self) -> None:
        def inner() -> None: ...
        def open() -> None: ...
        inner()
        open()
        self.open()
        from b import far
        far()
""",
        "b.py": "def far() -> None: ...\n",
    }
    _, _, result = _measured(tmp_path, "Python", project)

    assert result.missed == ()
    assert result.left_out == {"local definition": 2}
    assert _counts(result)["All methods"] == (1, 1, 1)
    assert _counts(result)["Functions"] == (1, 1, 1)  # imported there, but not local
