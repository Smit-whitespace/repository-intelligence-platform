"""Tests for what a TypeScript call gives, and when it still fits."""

import pytest

from app.graph.call_change import call_fits_by_place, taken_by_rest
from app.graph.impact import Impact
from app.graph.snapshot import Readings, build_snapshot
from app.graph.syntax import Parameter
from app.graph.typescript_reader import read_typescript
from app.graph.uses import CallShape
from tests.graph.test_impact import impact_of, shown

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
        # An element gives one object, and a template its pieces.
        ("run", "const x = <a.run a={1} />", CallShape(1, is_element=True)),
        ("run", "<a.run>x</a.run>", CallShape(1, is_element=True)),
        ("run", "<a.run {...x} />", CallShape(1, is_element=True)),
        ("run", "[<a.run />, <a.run b />]", CallShape(1, is_element=True)),
        ("run", "run`a${1}`", None),
        # Two calls on one line.
        ("run", "run(1); run(2)", CallShape(1)),
        ("run", "run(1); run(1, 2)", None),
        ("run", "run(1); run(1, 2); run(1)", None),
        ("run", "run(run(1), 2)", None),
        ("run", "run(1); <a.run />", None),
        ("run", "run({}); <a.run />", None),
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


def parameters(text: str) -> tuple[Parameter, ...]:
    [item] = read_typescript("a.ts", f"function f({text}) {{}}").definitions

    return item.parameters or ()


@pytest.mark.parametrize(
    ("old", "new", "given", "fits"),
    [
        # One more at the end, or one less that was not given.
        ("a: A", "a: A, b?: B", 1, True),
        ("a: A", "a: A, b = 1", 1, True),
        ("a: A", "a: A, ...b: B[]", 1, True),
        ("a: A, b?: B", "a: A", 1, True),
        ("a: A, b?: B", "a: A", 2, False),
        ("a: A, ...b: B[]", "a: A", 1, True),
        ("a: A, ...b: B[]", "a: A", 2, False),
        # A new name only.
        ("a: A, b: B", "a: A, c: B", 2, True),
        ("a: A, b: B", "c: A, d: B", 2, True),
        ("a, b", "c, d", 2, True),
        ("...a: A[]", "...b: A[]", 3, True),
        # A new name and something else: it may be another parameter.
        ("a: A, b?: B", "c: A", 1, False),
        ("a: A, b?: B", "a: A, c?: B, d?: D", 2, False),
        ("a: A, b?: B", "a: A, c: B", 2, False),
        # Required.
        ("a: A", "a: A, b: B", 1, False),
        ("a: A, b?: B", "a: A, b: B", 1, False),
        ("a: A, b?: B", "a: A, b: B", 2, True),
        ("a: A, b: B, c?: C", "a: A, b?: B", 1, True),
        # Another order, or one before a given one.
        ("a: A, b: A", "b: A, a: A", 2, False),
        ("a: A", "x: A, a?: A", 1, False),
        ("a: A, b?: B", "a: A, x?: B, b?: B", 1, True),
        ("a: A, b?: B", "a: A, x?: B, b?: B", 2, False),
        # Into a rest parameter, or out of one.
        ("a: A, b: A", "a: A, ...b: A[]", 2, False),
        ("a: A, b?: A", "a: A, ...rest: A[]", 1, True),
        ("a: A, ...b: A[]", "a: A, b?: A, ...c: A[]", 2, False),
        ("a: A, ...b: A[]", "a: A, b?: A, ...c: A[]", 1, True),
        ("a: A, ...b: B[]", "a: A, ...b: C[]", 2, False),
        # Another type.
        ("a: A, b?: B", "a: C", 1, False),
        ("a, b?: B", "a: A", 1, False),
        ("a = 1, b?: B", "a = '1'", 1, False),
        ("a: A = 1, b?: B", "a: A = 2", 1, True),
        ("a: { b: 1 }, b?: B", "a: {\n  b: 1\n}", 1, True),
        # What is taken out of an object can't be seen.
        ("{ a }: P, b?: B", "{ a }: P", 1, False),
        ("a: P, b?: B", "{ a }: P", 1, False),
        ("a: A, { b }?: P", "a: A", 1, True),
        # More than there was a parameter for.
        ("a: A", "a: A, b: B", 2, False),
        ("a: A", "b: A", 2, False),
    ],
)
def test_a_call_that_means_the_same(
    old: str,
    new: str,
    given: int,
    fits: bool,
) -> None:
    shape = CallShape(given)

    assert call_fits_by_place(shape, parameters(old), parameters(new)) is fits


def test_a_type_parameter_may_be_another_type() -> None:
    old = "export function run<T extends A>(a: T, b?: B) {}\n"
    same = "export function run<T extends A>(a: T) {}\n"
    other = "export function run<T extends C>(a: T) {}\n"
    calls = 'import { run } from "./a"\nrun(1)\n'

    assert listed(change_of(old, same, calls)) == []
    assert listed(change_of(old, other, calls)) == [
        ("run", 'no longer takes "b"', [2]),
    ]


@pytest.mark.parametrize("shape", [None, CallShape(1, has_star=True)])
def test_a_call_that_hides_something_is_never_sure(
    shape: CallShape | None,
) -> None:
    same = parameters("a: A")

    assert not call_fits_by_place(shape, same, same)


@pytest.mark.parametrize(
    ("old", "new", "change"),
    [
        ("a, b", "a, ...c", '"...c" now takes "b"'),
        ("a, b, c?", "...all", '"...all" now takes "a"'),
        ("a", "a, ...b", None),
        ("a, ...b", "a, ...c", None),
        ("a, b", "a, c", None),
    ],
)
def test_what_a_rest_parameter_takes_over(
    old: str,
    new: str,
    change: str | None,
) -> None:
    assert taken_by_rest(parameters(old), parameters(new)) == change


CALLS = """\
import { run } from "./a"
run(1)
run(1, 2)
run(1, 2, 3)
run(...x)
"""


def change_of(old: str, new: str, calls: str = CALLS) -> Impact:
    return impact_of(
        {"src/a.ts": old, "src/b.ts": calls},
        {"src/a.ts": new},
    )


def listed(impact: Impact) -> list[tuple[str, str, list[int]]]:
    return [
        (item.name, item.what, [place.line for place in item.places])
        for item in impact.items
    ]


FUNCTION = "export function run({}) {{}}\n"


@pytest.mark.parametrize(
    ("old", "new", "expected"),
    [
        (
            "a: A, b?: B, c?: C",
            "a: A, b?: B",
            [("run", 'no longer takes "c"', [4, 5])],
        ),
        (
            "a: A, b?: B, c?: C",
            "a: A, b: B, c?: C",
            [("run", 'now requires "b"', [2, 5])],
        ),
        (
            "a: A, b?: B, c?: C",
            "a: A, ...rest: B[]",
            [("run", '"...rest" now takes "b"', [3, 4, 5])],
        ),
        ("a: A, b?: B, c?: C", "x: A, y?: B, z?: C", []),
        ("a: A, b?: B, c?: C", "a: A, b?: B, c?: C, d = 1", []),
    ],
)
def test_only_calls_that_may_break_are_listed(
    old: str,
    new: str,
    expected: list[tuple[str, str, list[int]]],
) -> None:
    impact = change_of(FUNCTION.format(old), FUNCTION.format(new))

    assert listed(impact) == expected


def test_an_overloaded_function_can_not_be_told() -> None:
    first = "export function run(a: string): void\n"
    second = "export function run(a: number, b: B): void\n"
    old = first + second + FUNCTION.format("a: any, b?: B, c?: C")
    new = first + FUNCTION.format("a: any")

    [(_, _, lines)] = listed(change_of(old, new))

    assert lines == [2, 3, 4, 5]


def test_a_constructor() -> None:
    impact = change_of(
        "export class S { constructor(a: A, b?: B) {} }\n",
        "export class S { constructor(a: A) {} }\n",
        'import { S } from "./a"\nnew S(1)\nnew S(1, 2)\n',
    )

    assert listed(impact) == [
        ("S.constructor", 'no longer takes "b"', [3]),
    ]


@pytest.mark.parametrize(
    ("old", "new", "calls", "elements"),
    [
        # Props for the first time, or no more.
        ("", "props: Props", [3], []),
        ("", "props?: Props", [], []),
        ("", "{ a, b }: Props", [3], []),
        ("props: Props", "", [3], []),
        # Another name, or taken apart.
        ("props: Props", "{ a, b }: Props", [], []),
        ("props: Props", "{ a, b }: Other", [3], []),
        ("props: Props", "options: Other", [3], []),
        ("props: Props, ref?: Ref", "props: Props", [], []),
        # An element never gives more than the props.
        ("props: Props", "props: Props, more: More", [3], [2]),
    ],
)
def test_an_element_always_gives_one_object(
    old: str,
    new: str,
    calls: list[int],
    elements: list[int],
) -> None:
    impact = impact_of(
        {
            "src/a.tsx": FUNCTION.format(old),
            "src/b.tsx": 'import * as a from "./a"\n'
            "const x = <a.run />\n"
            f"a.run({'x' if old else ''})\n",
        },
        {"src/a.tsx": FUNCTION.format(new)},
    )

    assert [line for _, _, lines in listed(impact) for line in lines] == sorted(
        [*calls, *elements],
    )


def test_a_component_that_is_removed() -> None:
    before = {
        "src/a.tsx": FUNCTION.format("") + "export const other = 1\n",
        "src/b.tsx": 'import * as a from "./a"\nconst x = <a.run />\n',
    }

    impact = impact_of(before, {"src/a.tsx": "export const other = 1\n"})

    assert shown(impact.items) == [("run", "was removed", ["src/b.tsx:2"])]


def test_an_element_of_an_overloaded_component_can_not_be_told() -> None:
    first = "export function run(a: A): void\n"
    second = "export function run(a: A, b: B): void\n"
    impact = impact_of(
        {
            "src/a.tsx": first + second + FUNCTION.format("a: any"),
            "src/b.tsx": 'import * as a from "./a"\nconst x = <a.run />\n',
        },
        {"src/a.tsx": first + FUNCTION.format("a: any")},
    )

    assert [lines for _, _, lines in listed(impact)] == [[2]]


def test_a_method_above_that_did_not_change() -> None:
    base = "export class A { go(a: A, b?: B) {} }\n"
    below = (
        'import {{ A }} from "./base"\n'
        "export class C extends A {{ go({}) {{}} }}\n"
    )
    impact = impact_of(
        {
            "src/base.ts": base,
            "src/a.ts": below.format("a: A, b?: B"),
            "src/b.ts": 'import { A } from "./base"\n'
            "function f(x: A) {\n  x.go(1)\n  x.go(1, 2)\n}\n",
        },
        {"src/a.ts": below.format("a: A")},
    )

    assert shown(impact.items) == [
        ("A.go", 'no longer takes "b"', ["src/b.ts:4", "src/base.ts:1"]),
    ]


def test_an_overloaded_method_above_can_not_be_told() -> None:
    below = (
        'import {{ A }} from "./base"\n'
        "export class C extends A {{ go({}) {{}} }}\n"
    )
    impact = impact_of(
        {
            "src/base.ts": "export class A {\n  go(a: A): void\n"
            "  go(a: A, b: B): void\n  go(a: A, b?: B) {}\n}\n",
            "src/a.ts": below.format("a: A, b?: B"),
            "src/b.ts": 'import { A } from "./base"\n'
            "function f(x: A) {\n  x.go(1)\n}\n",
        },
        {"src/a.ts": below.format("a: A")},
    )

    [item] = impact.items

    assert "src/b.ts:3" in [f"{p.path}:{p.line}" for p in item.places]


def test_a_call_this_change_wrote_counts_as_updated() -> None:
    before = {"src/a.ts": FUNCTION.format("a: A"), "src/b.ts": CALLS}
    impact = impact_of(
        before,
        {
            "src/a.ts": FUNCTION.format("a: A, b: B"),
            "src/b.ts": CALLS.replace("run(1)\n", "run(1, 9)\n"),
        },
    )
    [item] = impact.items

    assert [place.line for place in item.places] == [3, 4, 5]
    assert item.already_updated == 1
