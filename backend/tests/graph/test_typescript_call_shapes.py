"""Tests for what a TypeScript call gives."""

import pytest

from app.graph.snapshot import Readings, build_snapshot
from app.graph.uses import CallShape

LIB = """\
export function run(a?: any, b?: any) {}
export const arrow = (a?: any) => 1
export class Store {
  constructor(a?: any) {}
  go(a?: any) {}
  static open(a?: any) {}
}
export class Below extends Store {
  go(a?: any) {}
  constructor() { super(1, 2) }
}
export const api = { list(a?: any) {} }
"""


def shapes(name: str, code: str, path: str = "b.tsx") -> list[CallShape | None]:
    snapshot = build_snapshot(
        {
            "a.ts": LIB,
            "b.tsx": 'import * as a from "./a"\n'
            'import { run, arrow, Store, Below, api } from "./a"\n' + code,
        },
        Readings(),
    )

    return [
        use.call
        for use in snapshot.uses_of(("a.ts", name))
        if use.path == path and use.kind == "call"
    ]


@pytest.mark.parametrize(
    ("name", "code", "shape"),
    [
        ("run", "run()", CallShape(0)),
        ("run", "run(1, 2)", CallShape(2)),
        ("run", "a.run(1, /* why */ 2,)", CallShape(2)),
        ("run", "run?.(1)", CallShape(1)),
        ("run", "(run as any)!(1)", CallShape(1)),
        ("run", "run<string>(1)", CallShape(1)),
        ("run", "run({ a: 1, b: 2 }, () => [1, 2])", CallShape(2)),
        ("run", "run(...x, 2)", CallShape(1, has_star=True)),
        ("run", "run(...x)", CallShape(0, has_star=True)),
        ("arrow", "arrow(1)", CallShape(1)),
        ("api.list", "api.list(1)", CallShape(1)),
        ("Store", "new Store(1)", CallShape(1)),
        ("Store.constructor", "new Store(1)", CallShape(1)),
        ("Store.constructor", "new Store", CallShape(0)),
        ("Store.go", "new Store(1, 2).go(3)", CallShape(1)),
        ("Store.open", "Store.open(3)", CallShape(1)),
        # Also through a method that overrides it.
        ("Below.go", "function f(s: Store) { s.go(3) }", CallShape(1)),
        # An element gives an object, and a template its pieces.
        ("run", "const x = <a.run a={1} />", None),
        ("run", "run`a${1}`", None),
        # Two calls on one line.
        ("run", "run(1); run(2)", CallShape(1)),
        ("run", "run(1); run(1, 2)", None),
        ("run", "run(1); run(1, 2); run(1)", None),
        ("run", "run(run(1), 2)", None),
        ("run", "run(1); <a.run />", None),
        ("run", "run(1); run(...x)", None),
    ],
)
def test_what_a_call_gives(
    name: str,
    code: str,
    shape: CallShape | None,
) -> None:
    assert shapes(name, code) == [shape]


def test_what_super_gives() -> None:
    assert shapes("Store.constructor", "", path="a.ts") == [CallShape(2)]


def test_a_call_with_a_mistake_in_it_gives_nothing_sure() -> None:
    assert shapes("run", "run(1, = 2)\n") in ([], [None])


def test_only_calls_have_a_shape() -> None:
    snapshot = build_snapshot(
        {"a.ts": LIB, "b.ts": 'import { run } from "./a"\nconst x = run\n'},
        Readings(),
    )

    assert [use.call for use in snapshot.uses_in("b.ts")] == [None, None]
