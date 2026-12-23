"""A small fixed project, measured with the real mypy and TypeScript.

TypeScript runs only where node and ``frontend/node_modules`` are. The
variable ``RIP_NODE_MODULES`` names another folder, for a worktree without.
"""

import os
import shutil
from dataclasses import replace
from pathlib import Path

import pytest

from app.graph.snapshot import Readings, build_snapshot
from eval.graph import __main__ as command
from eval.graph.compare import PYTHON, TYPESCRIPT, Answer, Comparison, Listed, compare, listed_uses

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


def _measured(folder: Path, language: str) -> tuple[Listed, Answer, Comparison]:
    for name, text in PROJECT.items():
        (folder / name).write_text(text, encoding="utf-8")

    chosen = PYTHON if language == "Python" else TYPESCRIPT
    listed = listed_uses(build_snapshot(PROJECT, Readings()), chosen)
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
