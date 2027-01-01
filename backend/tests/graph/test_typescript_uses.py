"""Tests for finding who uses which TypeScript definition."""

import time

import pytest

from app.graph import typescript_joined
from app.graph.snapshot import Readings, Snapshot, build_snapshot

LIB = """\
export function run(x?: unknown) {}
export class Store {
  static open() {}
  get() {}
  put = () => {}
}
export const api = { list() {}, find: () => 1, size: 3 }
export interface Props { a: string }
export type Id = string
export enum Color { Red }
export default function main() {}
"""


def graph(main: str, **others: str) -> Snapshot:
    """``main`` is main.tsx, beside lib.ts and any others: ``ui_tsx``."""

    files = {name.replace("_", "."): text for name, text in others.items()}

    return build_snapshot(
        {"lib.ts": LIB, "main.tsx": main} | files,
        Readings(),
    )


def found(
    snapshot: Snapshot,
    path: str = "main.tsx",
) -> list[str]:
    """What a file uses, imports left out: ``"3 call run"``."""

    uses = sorted(
        (use.line, f"{use.kind} {use.target[1]}")
        for use in snapshot.uses_in(path)
        if use.kind != "import"
    )

    return [f"{line} {text}" for line, text in uses]


def in_main(main: str, **others: str) -> list[str]:
    return found(graph(main, **others))


# --- Imports -------------------------------------------------------------


def test_named_renamed_default_and_namespace_imports() -> None:
    snapshot = graph("""\
import main, { run, run as go } from "./lib"
import * as lib from "./lib"
run()
go()
main()
lib.run()
lib.default()
lib["run"]()
""")

    assert found(snapshot) == [
        "3 call run",
        "4 call run",
        "5 call main",
        "6 call run",
        "7 call main",
        "8 call run",
    ]
    assert [
        (use.line, use.target[1])
        for use in snapshot.uses_in("main.tsx")
        if use.kind == "import"
    ] == [(1, "main"), (1, "run")]


def test_a_type_import_is_an_import() -> None:
    snapshot = graph("""\
import type { Props } from "./lib"
import {
  type Id,
} from "./lib"
let a: Props, b: Id
""")

    assert [
        f"{use.line} {use.kind} {use.target[1]}"
        for use in snapshot.uses_in("main.tsx")
    ] == ["1 import Props", "3 import Id", "5 type Id", "5 type Props"]


def test_names_are_followed_through_re_exports() -> None:
    snapshot = graph(
        """\
import { start, api, nested, Store } from "./barrel"
start()
api.list()
nested.run()
new Store()
""",
        barrel_ts="""\
import { api } from "./lib"
export { run as start } from "./lib"
export * from "./middle"
export * as nested from "./lib"
export { api }
""",
        middle_ts='export * from "./lib"\nexport * from "./barrel"\n',
    )

    assert found(snapshot) == [
        "2 call run",
        "3 call api.list",
        "3 name api",
        "4 call run",
        "5 call Store",
    ]
    assert [
        f"{use.path}:{use.line} {use.kind}"
        for use in snapshot.uses_of(("lib.ts", "run"))
    ] == [
        "barrel.ts:2 import",
        "main.tsx:1 import",
        "main.tsx:2 call",
        "main.tsx:4 call",
    ]


def test_two_stars_with_one_name_are_not_followed() -> None:
    assert in_main(
        'import { run } from "./barrel"\nrun()\n',
        barrel_ts='export * from "./lib"\nexport * from "./other"\n',
        other_ts="export function run() {}\n",
    ) == []


def test_a_nearer_export_goes_before_a_star() -> None:
    uses = in_main(
        """\
import { run, go } from "./top"
run()
go()
""",
        top_ts='export * from "./a"\nexport * from "./b"\n',
        a_ts='export * from "./deep"\nexport function run() {}\n',
        b_ts='export * from "./a"\nexport * from "./deep"\n',
        deep_ts='export * from "./top"\nexport function go() {}\n',
    )

    assert uses == ["2 call run", "3 call go"]


def test_a_nearer_export_hides_only_what_is_behind_it() -> None:
    files = {
        "main.ts": 'import { run } from "./top"\nrun()\n',
        "top.ts": 'export * from "./a"\n',
        "a.ts": 'export * from "./b"\nexport function run() {}\n',
        "b.ts": "export function run() {}\n",
    }
    snapshot = build_snapshot(files, Readings())

    assert [use.target for use in snapshot.uses_in("main.ts")] == [
        ("a.ts", "run"),
        ("a.ts", "run"),
    ]

    files["top.ts"] += 'export * from "./b"\n'

    assert build_snapshot(files, Readings()).uses_in("main.ts") == ()


def test_a_barrel_of_many_stars_takes_little_work(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    asked = 0
    module = typescript_joined._Exports.module

    def counting(self: object, path: str, name: str) -> str | None:
        nonlocal asked
        asked += 1

        return module(self, path, name)  # type: ignore[arg-type]

    monkeypatch.setattr(typescript_joined._Exports, "module", counting)
    many = 300
    files = {f"m{n}.ts": f"export const v{n} = 1\n" for n in range(many)}
    files["all.ts"] = "".join(
        f'export * from "./m{n}"\n' for n in range(many)
    )
    names = ", ".join(f"v{n}" for n in range(many))
    files["main.ts"] = f'import {{ {names} }} from "./all"\n'

    snapshot = build_snapshot(files, Readings())

    assert len(snapshot.uses_in("main.ts")) == many
    assert asked < 10 * many


def test_a_star_does_not_pass_on_the_default() -> None:
    assert in_main(
        'import x from "./barrel"\nx()\n',
        barrel_ts='export * from "./lib"\n',
    ) == []


def test_aliases_of_the_configuration_are_followed() -> None:
    snapshot = build_snapshot(
        {
            "web/tsconfig.json": '{"references": [{"path": "./tsconfig.app.json"}]}',
            "web/tsconfig.app.json": (
                '{"compilerOptions": {"paths": {"@/*": ["./src/*"]}}}'
            ),
            "web/src/lib.ts": LIB,
            "web/src/main.ts": 'import { run } from "@/lib"\nrun()\n',
        },
        Readings(),
    )

    assert found(snapshot, "web/src/main.ts") == ["2 call run"]
    assert snapshot.not_followed == ()
    assert snapshot.syntax("web/tsconfig.json") is None


def test_an_exported_name_is_a_use() -> None:
    assert in_main("""\
function run() {}
type Props = {}
export { run as go }
export default Props
""") == ["3 name run", "4 name Props"]


# --- Scopes --------------------------------------------------------------


@pytest.mark.parametrize(
    "code",
    [
        "function f(run) { run() }",
        "function f(run = 1) { run() }",
        "function f({ run }) { run() }",
        "function f({ a: run }) { run() }",
        "function f({ a: [run = 2] }) { run() }",
        "function f(...run) { run() }",
        "const f = run => run()",
        "const f = (run) => run()",
        "const f = async (run) => { if (1) { run() } }",
        "function f() { const run = 1; run() }",
        "function f() { run(); function run() {} }",
        "function f() { run(); if (1) { var run = 2 } }",
        "{ let run = 1; run() }",
        "{ class run {}; new run() }",
        "{ enum run {}; run() }",
        "{ const { a, ...run } = x; run() }",
        "try {} catch (run) { run() }",
        "try {} catch ({ run }) { run() }",
        "for (const run of []) run()",
        "for (const run in {}) { run() }",
        "for (const [run] of []) { run() }",
        "for (let run = 0; run < 1; run++) { run() }",
        "switch (1) { case 1: let run = 1; run() }",
        "const f = function run() { run() }",
        "const C = class run { m() { run() } }",
        "class C { m(run) { run() } }",
        "class C { static { var run = 1; run() } }",
        "const o = { m(run) { run() } }",
        "const o = { set m(run) { run() } }",
        "with (x) { run() }",
        "enum E { run = 1, b = run }",
        "namespace N { const run = 1; run() }",
        "namespace N { export const run = 1 } namespace N { run() }",
        "a.run(); a?.run; x = { run: 1 }",
        "run: for (;;) { break run }",
        "const f = <run,>(x: run) => 1",
        "let x: { run: string; run2(run: 1): void }",
        "let x = <run a='1'></run>",
        "let x = <a run={1} />",
    ],
)
def test_a_name_that_hides_the_import_is_no_use(code: str) -> None:
    main = f'import {{ run }} from "./lib"\n{code}\n;run()\n'

    # The one after it shows that the import itself was understood.
    assert in_main(main) == ["3 call run"]


@pytest.mark.parametrize(
    "code",
    [
        "type A<Props> = Props",
        "function f<Props>(a: Props): Props {}",
        "const f = <Props,>(a: Props) => a as Props",
        "class C<Props> { a: Props; m(): Props {} }",
        "class C { m<Props>(a: Props) {} }",
        "interface I<Props> { a: Props }",
        "type A = { [Props in 'a']: Props }",
        "type A<T> = T extends (infer Props)[] ? Props : 1",
        "type A<T> = T extends (a: infer Props) => 1 ? Props : 1",
        "type A = <Props>(a: Props) => Props",
        "function f() { type Props = 1; let a: Props }",
        "function f() { interface Props {}; let a: Props }",
        "let a: ns.Props",
        "let a: { Props: 1 }",
        "{ const Props = 1; Props }",
    ],
)
def test_a_type_that_hides_the_import_is_no_use(code: str) -> None:
    main = f'import {{ type Props }} from "./lib"\n{code}\n;let a: Props\n'

    assert in_main(main) == ["3 type Props"]


def test_types_and_values_are_separate_worlds() -> None:
    assert in_main("""\
import { Props, run } from "./lib"
function f(Props: number, run: Props) { return Props }
function g<run>(a: run) { run() }
""") == ["2 type Props", "3 call run"]


def test_a_type_and_a_value_of_one_name() -> None:
    snapshot = graph(
        """\
import { Size } from "./size"
const a: Size = Size.parse()
{ const Size = 1; let b: Size = Size }
{ type Size = 1; let c: Size; Size.parse() }
""",
        size_ts="export type Size = 1\nexport const Size = { parse() {} }\n",
    )

    assert found(snapshot) == [
        "2 call Size.parse",
        "2 name Size",
        "2 type Size",
        "3 type Size",
        "4 call Size.parse",
        "4 name Size",
    ]


KINDS = """\
export function Image() {}
export const Text = () => null
export interface Request { url: string }
export type Alias = string
export class Both { go() {} }
export enum Color { Red }
export namespace Space { export type T = 1 }
export const Made = class { go() {} }
export default () => 1
"""


def test_a_type_is_no_use_of_a_value_and_the_other_way_round() -> None:
    uses = in_main(
        """\
import main, { Image, Text, Request, Alias } from "./kinds"
import * as kinds from "./kinds"
import type { Text as Again } from "./kinds"
function f(a: Image, b: Text, c: kinds.Image, d: main, e: Again) {}
new Request(); Alias(); kinds.Request()
class A extends Request implements Image {}
let a = <Request />, b: Array<Image>
""",
        kinds_ts=KINDS,
    )

    assert uses == []


def test_names_that_are_types_and_values() -> None:
    uses = in_main(
        """\
import { Image, Request, Both, Color, Space } from "./kinds"
let a: Request, b: Both, c: Color, d: Space.T, e: Color.Red
Image(); new Both(); Color.Red; Space
let f: typeof Image, g: typeof Both
let h: typeof Request
class A extends Both implements Request {}
""",
        kinds_ts=KINDS,
    )

    assert uses == [
        "2 type Both",
        "2 type Color",
        "2 type Color",
        "2 type Request",
        "2 type Space",
        "3 call Both",
        "3 call Image",
        "3 name Color",
        "3 name Space",
        "4 type Both",
        "4 type Image",
        "6 base Both",
        "6 base Request",
    ]


def test_a_class_in_a_constant_is_no_type() -> None:
    uses = in_main(
        """\
import { Made } from "./kinds"
function f(a: Made) { a.go() }
new Made().go()
""",
        kinds_ts=KINDS,
    )

    assert uses == ["3 call Made", "3 call Made.go"]


def test_specifiers_may_name_a_type_or_a_value() -> None:
    snapshot = graph(
        """\
import type { Image, Request } from "./kinds"
export { Image, Request }
export { Text, type Alias } from "./kinds"
""",
        kinds_ts=KINDS,
    )

    assert [
        f"{use.line} {use.kind} {use.target[1]}"
        for use in snapshot.uses_in("main.tsx")
    ] == [
        "1 import Image",
        "1 import Request",
        "2 name Image",
        "2 name Request",
        "3 import Alias",
        "3 import Text",
    ]


def test_types_of_an_imported_module() -> None:
    uses = in_main("""\
let a: import("./lib").Props
let b: import("./lib").Id | null, c: Array<import("./lib").Props>
type T = import("./lib").Props
type R = typeof import("./lib").run
type L = typeof import("./lib").api.list
class A implements import("./lib").Props {}
const d = x as import("./lib").Props
function f(s: import("./lib").Store): import("./lib").Id { s.get() }
let e: import("./lib").run
type Q = [import("./lib").Id, import("./lib").Props]
type C = string extends import("./lib").Id ? import("./lib").Props : 1
""")

    assert uses == [
        "1 type Props",
        "2 type Id",
        "2 type Props",
        "3 type Props",
        "4 type run",
        "5 type api",
        "5 type api.list",
        "6 base Props",
        "7 type Props",
        "8 call Store.get",
        "8 type Id",
        "8 type Store",
        "10 type Id",
        "10 type Props",
        "11 type Id",
        "11 type Props",
    ]


def test_typeof_a_member_of_a_member() -> None:
    uses = in_main("""\
import * as lib from "./lib"
type A = typeof lib.api.list
type B = typeof lib.api.list.length
""")

    assert uses == [
        "2 type api",
        "2 type api.list",
        "3 type api",
        "3 type api.list",
    ]


def test_a_module_that_is_not_awaited_is_a_promise() -> None:
    uses = in_main(
        """\
import("./odd").then()
const { then } = import("./odd")
;(import("./odd")).then()
""",
        odd_ts="export function then() {}\n",
    )

    assert uses == []


def test_uses_above_the_declaration_and_in_defaults() -> None:
    assert in_main("""\
start(later)
function start(a = later, { b = later } = {}) {}
const later = 1
start?.()
""") == [
        "1 call start",
        "1 name later",
        "2 name later",
        "4 call start",
    ]


def test_a_local_name_ends_with_its_scope() -> None:
    assert in_main("""\
import { run } from "./lib"
{ let run = 1 }
function f(run) {}
for (const run of []) {}
try {} catch (run) {}
const g = function run() {}
run()
""") == ["7 call run"]


# --- Members -------------------------------------------------------------


def test_members_of_a_top_level_object() -> None:
    assert in_main("""\
import { api } from "./lib"
api.list()
const f = api.find
api.missing()
const { list, size: n = 1 } = api
api.find().list()
function g(api) { api.list() }
""") == [
        "2 call api.list",
        "2 name api",
        "3 name api",
        "3 name api.find",
        "4 name api",
        "5 name api",
        "5 name api.list",
        "5 name api.size",
        "6 call api.find",
        "6 name api",
    ]


def test_methods_of_stated_and_built_objects() -> None:
    uses = in_main("""\
import { Store } from "./lib"
function f(a: Store, b: Store | null, c: Store | Id, d) {
  a.get()
  b?.get()
  c.get()
  d.get()
}
const built = new Store()
built.put()
new Store().get();
(d as Store).get()
let changed = new Store()
changed = other()
changed.get()
made().get()
Store.open()
Store.get()
built.open()
""")

    assert [use for use in uses if "." in use] == [
        "3 call Store.get",
        "4 call Store.get",
        "9 call Store.put",
        "10 call Store.get",
        "11 call Store.get",
        "16 call Store.open",
    ]


def test_a_cast_states_the_type() -> None:
    uses = in_main("""\
class A { go() {} }
class B { go() {} }
const a = new A() as unknown as B
a.go()
const b = (new A()) as const
b.go()
class C {
  a = (new A() as any) as B
  m() { this.a.go() }
}
""")

    assert [use for use in uses if ".go" in use] == [
        "4 call B.go",
        "6 call A.go",
        "9 call B.go",
    ]


def test_this_super_and_inherited_members() -> None:
    snapshot = graph("""\
class A {
  constructor() {}
  go() {}
  static make() {}
}
class B extends A {
  constructor(private other: A, plain: A) {
    super()
    this.go()
    this.other.go()
    this.plain.go()
  }
  own = new A()
  go() {
    super.go()
    this.own.go()
    const f = () => this.go()
    function g() { this.go() }
    const o = { m() { this.go() } }
  }
  static make() { super.make(); this.make() }
}
class C extends B { run() { this.go() } }
new C()
""")

    assert [
        f"{use.line} {use.target[1]} in {use.inside}"
        for use in snapshot.uses_in("main.tsx")
        if "." in use.target[1] and use.through is None
    ] == [
        "8 A.constructor in B.constructor",
        "9 B.go in B.constructor",
        "10 A.go in B.constructor",
        "13 A.constructor in B",
        "15 A.go in B.go",
        "16 A.go in B.go",
        "17 B.go in B.go",
        "21 A.make in B.make",
        "21 B.make in B.make",
        "23 B.go in C.run",
        "24 B.constructor in ",
    ]


def test_a_call_may_reach_an_override() -> None:
    snapshot = graph("""\
class A { go() {} }
class B extends A { go() {} }
function f(a: A, b: B) {
  a.go()
  b.go()
}
const exact = new A()
exact.go()
""")

    assert [
        (use.line, use.through)
        for use in snapshot.uses_of(("main.tsx", "B.go"))
    ] == [(4, "A"), (5, None)]
    assert [
        (use.line, use.through)
        for use in snapshot.uses_of(("main.tsx", "A.go"))
    ] == [(4, None), (5, "A"), (8, None)]
    assert snapshot.related(("main.tsx", "A.go")) == (("main.tsx", "B.go"),)


def test_same_named_methods_are_told_apart() -> None:
    uses = in_main("""\
class A { go() {} static go2() {} }
class B { go() {} go = 1 }
class C { go = 1 }
class D extends C {}
class E extends unknown { }
function f(a: A, b: Other, d: D, e: E, i: I) {
  a.go()
  b.go()
  d.go()
  e.go()
  i.go()
  a.go2()
}
interface I { go(): void }
""")

    assert [use for use in uses if "." in use] == ["7 call A.go"]


def test_a_new_object_calls_the_class_and_its_constructor() -> None:
    snapshot = graph("""\
class A { constructor(a: number) {} }
new A(
  1,
)
""")

    for name in ("A", "A.constructor"):
        assert [
            (use.kind, use.line, use.end_line)
            for use in snapshot.uses_of(("main.tsx", name))
        ] == [("call", 2, 4)]


def test_an_exported_object_with_a_stated_type() -> None:
    uses = in_main(
        """\
import { stated, built, open, old } from "./made"
stated.get()
built.get()
open.get()
old.get()
""",
        made_ts="""\
import { Store } from "./lib"
export const stated: Store = make()
export const built = new Store()
export let open = new Store()
export var old = new Store()
""",
    )

    # Another file may see what ``let`` and ``var`` hold later.
    assert uses == [
        "2 call Store.get",
        "2 name stated",
        "3 call Store.get",
        "3 name built",
        "4 name open",
        "5 name old",
    ]


NESTED = """\
class Z {{ constructor() {{}} go() {{}} }}
class A extends Z {{ go() {{}}
  {code}
}}
"""


@pytest.mark.parametrize(
    "code",
    [
        "m() { return class { go() {} k() { this.go() } } }",
        "m() { class B { go() {} k() { this.go() } } }",
        "m() { return class { go() {} f = this.go } }",
        "m() { return class { go() {} f = () => this.go() } }",
        "m() { return class { static go() {} static { this.go() } } }",
        "k = class { go() {} q() { this.go() } }",
        "static { class B { go() {} q() { this.go() } } }",
        "m() { class E extends Error { constructor() { super() } } }",
        "m() { class E extends Error { q() { super.go() } } }",
    ],
)
def test_this_and_super_of_a_nested_class(code: str) -> None:
    uses = in_main(NESTED.format(code=code))

    assert [use for use in uses if "." in use] == []


@pytest.mark.parametrize(
    "code",
    [
        "m() { return class extends this.go() {} }",
        "m() { return class { [this.go()]() {} } }",
        "m() { return class { [this.go()] = 1 } }",
        "m() { return class { k() {} static [this.go()]() {} } }",
    ],
)
def test_this_around_a_nested_class(code: str) -> None:
    uses = in_main(NESTED.format(code=code))

    # A.go replaces Z.go, so it counts as used too.
    assert [use for use in uses if "." in use] == [
        "3 call A.go",
        "3 call Z.go",
    ]


def test_a_computed_name_does_not_see_its_own_class() -> None:
    assert in_main("class A { static go() {} static [this.go()]() {} }") == []


@pytest.mark.parametrize(
    "code",
    [
        "function f(a: A) { return a.constructor }",
        "function f(a: A) { const { constructor } = a }",
        "class B extends A { m() { return super.constructor } }",
        "class B extends A { m() { return this.constructor } }",
    ],
)
def test_the_property_constructor_is_not_the_written_one(code: str) -> None:
    uses = in_main(f"class A {{ constructor() {{}} }}\n{code}\n")

    assert [use for use in uses if "." in use] == []


GUARDED = """\
class A {{ go() {{}} s: A }}
class B {{ go() {{}} }}
function f(a: A, x: any) {{
  {code}
}}
"""


@pytest.mark.parametrize(
    "code",
    [
        "if (a instanceof B) a.go()",
        "if (x && a instanceof B) { a.go() }",
        "if (!(a instanceof B)) {} else a.go()",
        "if (!(a instanceof B)) return; a.go()",
        "if (!(a instanceof B)) { throw x } a.go()",
        "if (a instanceof B) {} else { return } a.go()",
        "return a instanceof B ? a.go() : 1",
        "return a instanceof B && a.go()",
        "while (a instanceof B) a.go()",
        "while (!(a instanceof B)) {} a.go()",
        "const is = a instanceof B; if (is) a.go()",
        "assert(a instanceof B); a.go()",
        "if (a.s instanceof B) a.s.go()",
        "if (a instanceof B) { const { go } = a }",
        "if (a instanceof B) x(() => a.go())",
    ],
)
def test_after_instanceof_an_object_is_unknown(code: str) -> None:
    uses = in_main(GUARDED.format(code=code))

    assert [use for use in uses if "." in use] == []


@pytest.mark.parametrize(
    "code",
    [
        "if (x instanceof B) a.go()",
        "if (a instanceof B) {} a.go()",
        "if (a instanceof B) return; a.go()",
        "if (a.s instanceof B) a.go()",
        "if (a instanceof B) { const a = new A(); a.go() }",
        "x(a instanceof B ? 1 : 2); { a.go() }",
    ],
)
def test_instanceof_says_nothing_of_other_places(code: str) -> None:
    uses = in_main(GUARDED.format(code=code))

    assert [use for use in uses if "." in use] == ["4 call A.go"]


def test_a_name_is_used_after_instanceof_too() -> None:
    uses = in_main("""\
import { Store, api } from "./lib"
if (api instanceof Store) api.list()
""")

    assert uses == ["2 name Store", "2 name api"]


def test_a_spread_may_replace_the_members_before_it() -> None:
    uses = in_main("""\
const o = { go() {}, stop() {}, ...x, stop() {}, end() {} }
o.go()
o.stop()
o.end()
""")

    assert uses == [
        "2 name o",
        "3 call o.stop",
        "3 name o",
        "4 call o.end",
        "4 name o",
    ]


# --- JSX, lazy and modules at run time -----------------------------------


def test_elements_are_calls() -> None:
    snapshot = graph(
        """\
import { Card } from "./ui"
import * as ui from "./ui"
const a = <Card title={1}>
  <ui.Card
    x={1}
  />
  <card /><my-card />
</Card>
function Row(props: { Card: any }) { return <props.Card /> }
""",
        ui_tsx="export const Card = () => null\n",
    )

    assert [
        (use.kind, use.line, use.end_line, use.inside)
        for use in snapshot.uses_of(("ui.tsx", "Card"))
        if use.kind != "import"
    ] == [("call", 3, 3, "a"), ("call", 4, 6, "a")]


def test_lazy_uses_the_default_export() -> None:
    assert sorted(
        f"{use.line} {use.target[1]}"
        for use in graph("""\
import { lazy } from "react"
const A = lazy(() => import("./lib"))
const B = lazy(() => import("./lib").then((m) => ({ default: m.Store })))
const C = lazy(() => import("./lib").then(({ run }) => ({ default: run })))
const D = lazy(() => import("./missing"))
import("./lib")
<A />;
""").uses_in("main.tsx")
    ) == ["2 main", "3 Store", "4 run", "7 A"]


def test_a_lazy_of_the_project_is_not_reacts() -> None:
    assert in_main("""\
const lazy = (f) => f
lazy(() => import("./lib"))
""") == ["2 call lazy"]


def test_modules_loaded_with_await() -> None:
    assert in_main("""\
async function f() {
  const lib = await import("./lib")
  lib.run()
  const { api, run: go } = await import("./lib")
  ;(await import("./lib")).run()
}
""") == ["3 call run", "4 name api", "4 name run", "5 call run"]


def test_mocks_of_a_module_are_no_uses() -> None:
    snapshot = build_snapshot(
        {
            "lib.ts": LIB,
            "lib.test.ts": """\
import { run } from "./lib"
vi.mock("./lib", () => ({ run: vi.fn() }))
jest.mock("./lib")
run()
""",
        },
        Readings(),
    )

    assert found(snapshot, "lib.test.ts") == ["4 call run"]
    assert snapshot.tests_importing(["lib.ts"]) == ("lib.test.ts",)


# --- Types ---------------------------------------------------------------


def test_the_kinds_of_types_and_bases() -> None:
    assert in_main("""\
import { Store, Props, api, Id, run } from "./lib"
class A extends Store implements Props {}
interface B extends Props, Map<Id, 1> {}
type C = typeof api
type D = keyof typeof api
let e = {} satisfies Props
let f = e as Id
type G = Parameters<typeof run>[0]
type H = typeof api.list
let i = f<Id>()
""") == [
        "2 base Props",
        "2 base Store",
        "3 base Props",
        "3 type Id",
        "4 type api",
        "5 type api",
        "6 type Props",
        "7 name e",
        "7 type Id",
        "8 type run",
        "9 type api",
        "9 type api.list",
        "10 call f",
        "10 type Id",
    ]


def test_types_through_a_namespace() -> None:
    assert in_main("""\
import * as lib from "./lib"
let a: lib.Props
class B extends lib.Store {}
const c = new lib.Store()
c.get()
function f(s: lib.Store) { s.get() }
""") == [
        "2 type Props",
        "3 base Store",
        "4 call Store",
        "5 call Store.get",
        "5 name c",
        "6 call Store.get",
        "6 type Store",
    ]


def test_stated_types_with_arguments_and_in_type_namespaces() -> None:
    uses = in_main("""\
import lib = require("./lib")
class Box<T> { get(): T {} #own() {} all() { this.#own() } }
function f(a: Box<lib.Id>, b?: Readonly<Box<1>>, c: () => Box<1>) {
  a.get()
  b.get()
  c.get()
}
""")

    assert [use for use in uses if "." in use] == [
        "2 call Box.#own",
        "4 call Box.get",
    ]


# --- Code that is broken, deep or not there ------------------------------


def test_what_encloses_a_use() -> None:
    snapshot = graph("""\
import { run } from "./lib"
run()
const a = run()
const b = { m() { run() }, n: run }
class C { p = run(); q() { const x = () => run() } }
export default () => run()
function f() { function g() { run() } }
""")

    assert sorted(
        (use.line, use.inside)
        for use in snapshot.uses_in("main.tsx")
        if use.kind != "import"
    ) == [
        (2, ""),
        (3, "a"),
        (4, "b.m"),
        (4, "b.n"),
        (5, "C"),
        (5, "C.q"),
        (6, "default"),
        (7, "f"),
    ]


def test_around_a_mistake_only_certain_names_count() -> None:
    snapshot = graph("""\
import { run, api } from "./lib"
api.list()
function f(run {
  run()
}
""")

    assert "main.tsx" in snapshot.partly_read
    assert found(snapshot) == ["2 call api.list", "2 name api"]


def test_a_damaged_class_does_not_inherit() -> None:
    uses = in_main("""\
class A { go() {} }
class B extends A {
  go( {}
  other() { this.go() }
}
function f(b: B) { b.go() }
""")

    assert "4 call A.go" not in uses
    assert "6 call A.go" not in uses


def test_following_uses_stops_at_the_deadline() -> None:
    files = {
        "lib.ts": LIB,
        "main.ts": 'import { run } from "./lib"\n' + "run()\n" * 20_000,
    }
    readings = Readings()
    whole = build_snapshot(files, readings)
    part = build_snapshot(
        files,
        readings,
        deadline=time.monotonic() + 0.002,
    )

    assert whole.missing == 0
    assert part.missing > 0
    assert len(part.uses_in("main.ts")) < len(whole.uses_in("main.ts"))


@pytest.mark.parametrize(
    ("before", "inner", "after"),
    [
        ("(", "run()", ")"),
        ("{", "run()", "}"),
        ("f(() => {", "run()", "})"),
        ("[", "run()", "]"),
        ("<a>", "{run()}", "</a>"),
        ("a.", "run()", ""),
        ("x ? 1 : ", "run()", ""),
    ],
)
def test_deep_code_never_raises(before: str, inner: str, after: str) -> None:
    code = before * 5_000 + inner + after * 5_000
    snapshot = graph(f'import {{ run }} from "./lib"\nrun();\n{code}\n')

    assert "2 call run" in found(snapshot)
    assert snapshot.missing == 0


def test_a_long_line_of_base_classes_never_raises() -> None:
    classes = "".join(
        f"class C{number} extends C{number + 1} {{}}\n"
        for number in range(3_000)
    )
    snapshot = graph(
        f"{classes}class C3000 {{ go() {{}} }}\n"
        "function f(a: C0) { a.go() }\n",
    )

    assert snapshot.missing == 0
    assert [
        (use.line, use.kind)
        for use in snapshot.uses_of(("main.tsx", "C3000.go"))
    ] == [(3002, "call")]
    assert snapshot.partly_read == ()


def test_a_class_that_extends_itself() -> None:
    assert in_main("""\
class A extends B {}
class B extends A {}
new A().go()
""") == ["1 base B", "2 base A", "3 call A"]


def test_javascript_files_have_uses_too() -> None:
    snapshot = build_snapshot(
        {
            "a.mjs": "export const go = () => 1\n",
            "b.jsx": 'import { go } from "./a.mjs"\nconst x = <p>{go()}</p>\n',
        },
        Readings(),
    )

    assert found(snapshot, "b.jsx") == ["2 call go"]


def test_strings_with_escapes_are_read_like_the_reader_does() -> None:
    assert in_main("""\
import * as lib from "./\\u006cib"
lib["r\\x75n"]()
lib[`run`]()
""") == ["2 call run", "3 call run"]
