"""Tests for whose TypeScript calls a new signature reaches."""

import pytest

from app.graph.call_change import change_for_callers
from tests.graph.test_impact import impact_of, shown
from tests.graph.test_typescript_call_shapes import (
    FUNCTION,
    change_of,
    listed,
    parameters,
)

RUN = 'import { run } from "./a"\n'
NEW = 'import { S, B } from "./a"\n'


def overloads(*visible: str, inside: str = "x: any, y?: any") -> str:
    return "".join(
        [
            *(f"export function run({item}): void\n" for item in visible),
            FUNCTION.format(inside),
        ],
    )


def in_class(text: str) -> str:
    lines = text.replace("export function run", "go").splitlines()

    return "\n".join(["export class S {", *lines, "}", ""])


@pytest.mark.parametrize("is_method", [False, True])
@pytest.mark.parametrize(
    ("old", "new", "what", "lines"),
    [
        # The implementation, which no caller sees, stayed as it was.
        (
            overloads("x: string"),
            overloads("x: string, y: number"),
            'now requires "y"',
            [2, 3],
        ),
        (
            overloads("x: string", "x: number, y: string"),
            overloads("x: string"),
            'no longer takes "y"',
            [2, 3],
        ),
        (
            overloads("x: string", "x: number"),
            overloads("x: string"),
            "no longer has one of its signatures",
            [2, 3],
        ),
        (
            overloads("x: string", "x: number", "x: boolean"),
            overloads("x: string", "x: Date"),
            "no longer has one of its signatures",
            [2, 3],
        ),
        (
            overloads("x: string", "x: number, y: string"),
            overloads("x: string", "y: string, x: number"),
            "takes its arguments in a different order",
            [2, 3],
        ),
        (
            FUNCTION.format("x: any, y?: any"),
            overloads("x: any"),
            'no longer takes "y"',
            [3],
        ),
        (
            overloads("x: any, y?: any"),
            FUNCTION.format("x: any"),
            'no longer takes "y"',
            [3],
        ),
    ],
)
def test_only_the_visible_signatures_count(
    old: str,
    new: str,
    what: str,
    lines: list[int],
    is_method: bool,
) -> None:
    calls = 'run("s")\nrun(1, "s")\n'

    if is_method:
        impact = change_of(
            in_class(old),
            in_class(new),
            NEW + calls.replace("run", "new S().go"),
        )

        assert listed(impact) == [("S.go", what, lines)]

    else:
        impact = change_of(old, new, RUN + calls)

        assert listed(impact) == [("run", what, lines)]


@pytest.mark.parametrize(
    ("old", "new"),
    [
        # Only what callers don't see.
        (
            overloads("x: string", inside="x: any"),
            overloads("x: string", inside="z: any, y?: any"),
        ),
        # One more, an order of their own, a wider one, new names.
        (overloads("x: string"), overloads("x: number", "x: string")),
        (
            overloads("x: string", "x: number"),
            overloads("x: number", "x: string"),
        ),
        (
            overloads("x: string", "x: string, y?: number"),
            overloads("x: string, y?: number"),
        ),
        (
            overloads("x: string", "x: number"),
            overloads("a: string", "b: number"),
        ),
        (FUNCTION.format("x: any"), overloads("x: any", "x: any, y: any")),
    ],
)
def test_overloads_that_still_suit_every_caller(old: str, new: str) -> None:
    impact = change_of(old, new, RUN + 'run("s")\n')

    assert listed(impact) == []


def test_signatures_without_an_implementation_are_all_visible() -> None:
    first = "export declare function run(x: string): void\n"
    second = "export declare function run(x: string, y: number): void\n"

    impact = change_of(first + second, second, RUN + 'run("s")\n')

    assert [name for name, _, _ in listed(impact)] == ["run"]


@pytest.mark.parametrize(
    ("old", "new", "call"),
    [
        ("<T>(x?: T, y?: number)", "(x?: string)", "run<string>()"),
        ("<T>(y?: number)", "<T, U>()", "run<string>()"),
        ("(this: A, x: number, y?: B)", "(this: B, x: number)", "run(1)"),
        ("(x: number, y?: B)", "(this: B, x: number)", "run(1)"),
        ('(x: "a  b", y?: B)', '(x: "a b")', 'run("a  b")'),
        ("(x: `a  ${B}`, y?: B)", "(x: `a ${B}`)", 'run("a  b")'),
    ],
)
def test_what_a_call_can_not_show(old: str, new: str, call: str) -> None:
    impact = change_of(
        f"export function run{old} {{}}\n",
        f"export function run{new} {{}}\n",
        f"{RUN}{call}\n",
    )

    assert [lines for _, _, lines in listed(impact)] == [[2]]


@pytest.mark.parametrize(
    ("old", "new"),
    [
        ("(this: A, x: number, y?: B)", "(this:  A, x: number)"),
        ("<T  extends A>(x: T, y?: B)", "<T extends A>(x: T)"),
        ('(x: "a  b" |\n  "c", y?: B)', '(x: "a  b" | "c")'),
    ],
)
def test_the_same_types_written_with_other_spaces(old: str, new: str) -> None:
    impact = change_of(
        f"export function run{old} {{}}\n",
        f"export function run{new} {{}}\n",
        f"{RUN}run(1)\n",
    )

    assert listed(impact) == []


def test_the_type_parameters_of_a_class_are_those_of_its_constructor() -> None:
    impact = change_of(
        "export class S<T> { constructor(x?: T, y?: B) {} }\n",
        "export class S { constructor(x?: string) {} }\n",
        f"{NEW}new S<string>()\n",
    )

    assert [lines for _, _, lines in listed(impact)] == [[2]]


@pytest.mark.parametrize(
    ("old", "new", "change"),
    [
        ("id: string", "options: { id: string }", 'now requires "options"'),
        ("id?: string", "options?: Options", 'no longer takes "id"'),
        ("a: A, b: B", "a: A, c: C", 'now requires "c"'),
        ("b: B, h: H", "e: H, k: B", 'now requires "e"'),
        ("...a: A[]", "...b: B[]", 'no longer takes "...a"'),
        # A rename: the same type, or one that isn't stated.
        ("id: string", "key: string", None),
        ("id", "key: string", None),
        ("id: string", "key", None),
        ("id = 1", "key?: string", None),
        ("id = 1", 'key = "a"', None),
        ("...a: A[]", "...b: A[]", None),
        # The type alone is not looked at.
        ("id: string", "id: number", None),
        ("...a: A[]", "...a: B[]", None),
    ],
)
def test_a_new_name_with_a_new_type_is_another_parameter(
    old: str,
    new: str,
    change: str | None,
) -> None:
    assert (
        change_for_callers(parameters(old), parameters(new), "typescript")
        == change
    )


def test_calls_that_give_a_replaced_parameter_are_listed() -> None:
    impact = change_of(
        FUNCTION.format("a: A, id?: string"),
        FUNCTION.format("a: A, options?: { id: string }"),
        f'{RUN}run(1)\nrun(1, "s")\n',
    )

    assert listed(impact) == [("run", 'no longer takes "id"', [3])]


def test_an_override_may_state_its_types_in_its_own_words() -> None:
    impact = impact_of(
        {
            "src/a.ts": "export class S<T> { go(item: T, y?: B) {} }\n",
            "src/b.ts": 'import { S } from "./a"\n'
            "export class U extends S<User> { go(user: User) {} }\n",
        },
        {"src/a.ts": "export class S<T> { go(item: T) {} }\n"},
    )

    assert listed(impact) == []


CLASS = "export class S {{ {} }}\n"
BELOW = CLASS + "export class B extends S {{}}\n"


@pytest.mark.parametrize(
    ("old", "new", "what", "lines"),
    [
        ("", "constructor(x: number) {}", 'now requires "x"', [2, 4]),
        ("", "constructor(x?: number) {}", None, []),
        ("", "constructor() {}", None, []),
        ("constructor(x?: number) {}", "", 'no longer takes "x"', [3, 5]),
        ("constructor() {}", "", None, []),
    ],
)
def test_a_constructor_that_appears_or_goes(
    old: str,
    new: str,
    what: str | None,
    lines: list[int],
) -> None:
    calls = "new S()\nnew S(1)\nnew B()\nnew B(1)\n"

    if not old:
        # Without a constructor, a value was wrong before as well.
        calls = calls.replace("(1)", ".x")

    impact = change_of(BELOW.format(old), BELOW.format(new), NEW + calls)

    assert listed(impact) == (
        [] if what is None else [("S.constructor", what, lines)]
    )


BASE = "export class A { constructor(x: number, y?: number) {} }\n"


@pytest.mark.parametrize("is_other_file", [False, True])
@pytest.mark.parametrize(
    ("old", "new", "what", "lines"),
    [
        ("", "constructor(x: number) {}", 'no longer takes "y"', [3]),
        ("", "constructor(x: number, y?: number) {}", None, []),
        ("constructor(x: number, y?: number) {}", "", None, []),
        ("constructor() {}", "", 'now requires "x"', [2, 3]),
        (
            "",
            "constructor(x: string, y?: number) {}",
            "has a constructor with other types now",
            [2, 3],
        ),
    ],
)
def test_a_constructor_in_place_of_an_inherited_one(
    old: str,
    new: str,
    what: str | None,
    lines: list[int],
    is_other_file: bool,
) -> None:
    text = "export class S extends A {{ {} }}\n"
    before = {"src/b.ts": f"{NEW}new S(1)\nnew S(1, 2)\n"}

    if is_other_file:
        before["src/base.ts"] = BASE
        text = 'import {{ A }} from "./base"\n' + text

    else:
        text = BASE.replace("{", "{{").replace("}", "}}") + text

    impact = impact_of(
        {**before, "src/a.ts": text.format(old)},
        {"src/a.ts": text.format(new)},
    )

    assert listed(impact) == (
        [] if what is None else [("S.constructor", what, lines)]
    )


@pytest.mark.parametrize("base", ["External", "mixin(S)"])
def test_a_constructor_in_place_of_an_unknown_one(base: str) -> None:
    text = f"export class S extends {base} {{{{ {{}} }}}}\n"
    without = text.format("")
    own = text.format("constructor(x?: number) {}")
    calls = f"{NEW}new S()\nnew S(1)\n"

    assert listed(change_of(without, own, calls)) == [
        ("S.constructor", "has a constructor of its own now", [2, 3]),
    ]
    assert listed(change_of(own, without, calls)) == [
        ("S.constructor", "no longer has a constructor of its own", [2, 3]),
    ]


def test_super_and_elements_when_a_constructor_goes() -> None:
    impact = impact_of(
        {
            "src/a.tsx": CLASS.format("constructor(x?: number) {}"),
            "src/b.tsx": 'import { S } from "./a"\n'
            "class C extends S {\n"
            "  constructor() {\n"
            "    super(1)\n"
            "  }\n"
            "}\n"
            "class D extends S {\n"
            "  constructor() {\n"
            "    super()\n"
            "  }\n"
            "}\n"
            "new C(1)\n"
            "const x = <S />\n"
            "new S(); new S(1)\n",
        },
        {"src/a.tsx": CLASS.format("")},
    )

    assert listed(impact) == [
        ("S.constructor", 'no longer takes "x"', [4, 14]),
    ]


def test_a_base_that_changed_in_the_same_change() -> None:
    impact = impact_of(
        {
            "src/base.ts": BASE,
            "src/a.ts": 'import { A } from "./base"\n'
            "export class S extends A {}\n",
            "src/b.ts": f"{NEW}new S(1)\nnew S(1, 2)\n",
        },
        {
            "src/base.ts": "export class A {}\n",
            "src/a.ts": 'import { A } from "./base"\n'
            "export class S extends A { constructor(x: number) {} }\n",
        },
    )

    # Until now, S had the constructor that its base had until now.
    assert listed(impact) == [("S.constructor", 'no longer takes "y"', [3])]


def test_a_python_method_called_constructor_is_an_ordinary_one() -> None:
    text = "class S:\n    x = 1\n{}"
    impact = impact_of(
        {
            "app/a.py": text.format(""),
            "app/b.py": "from app.a import S\nS()\n",
        },
        {"app/a.py": text.format("    def constructor(self, x): ...\n")},
    )

    assert listed(impact) == []


@pytest.mark.parametrize("is_method", [False, True])
@pytest.mark.parametrize(
    ("old", "new", "what"),
    [
        # It goes with the one of its own type, not with the new one.
        (
            FUNCTION.format("x: string"),
            overloads("x: string, y: number", "x: number"),
            'now requires "y"',
        ),
        (
            overloads("x: string", "x: number"),
            overloads("x: string, y: number", "x: number", "x: boolean"),
            'now requires "y"',
        ),
        (
            FUNCTION.format("x: string, y: number"),
            overloads("x: number, y: number", "x: string, y: number, z: Z"),
            'now requires "z"',
        ),
        # Here one is new or gone, so it isn't the same one with a new type.
        (
            FUNCTION.format("x: string"),
            overloads("x: number", "x: boolean"),
            "no longer has one of its signatures",
        ),
        (
            overloads("x: string", "x: number"),
            FUNCTION.format("x: boolean"),
            "no longer has one of its signatures",
        ),
    ],
)
def test_an_old_signature_goes_with_the_one_of_its_types(
    old: str,
    new: str,
    what: str,
    is_method: bool,
) -> None:
    name, call = ("S.go", "new S().go") if is_method else ("run", "run")

    if is_method:
        old, new = in_class(old), in_class(new)

    impact = change_of(old, new, f'import {{ S, run }} from "./a"\n{call}("s")\n')

    assert listed(impact) == [(name, what, [2])]


def test_as_many_signatures_with_other_types_is_a_change_of_type() -> None:
    impact = change_of(
        overloads("x: string", "x: number"),
        overloads("x: Date", "x: number"),
        f'{RUN}run("s")\n',
    )

    assert listed(impact) == []


ACCESS = """\
export class S {{
  {}
  static make() {{
    return new S()
  }}
}}
export const other = () => new S()
"""
USERS = """\
import { S } from "./a"
new S()
class Q extends S {
  constructor() {
    super()
  }
}
class B extends S {}
new B()
new Q()
const x: S = S.make()
"""


@pytest.mark.parametrize(
    ("old", "new", "what", "places"),
    [
        ("", "private constructor() {}", "is now private", ["a:7", 2, 5, 8, 9]),
        ("", "protected constructor() {}", "is now protected", ["a:7", 2, 9]),
        (
            "constructor() {}",
            "private constructor() {}",
            "is now private",
            ["a:7", 2, 5, 8, 9],
        ),
        (
            "public constructor() {}",
            "protected constructor() {}",
            "is now protected",
            ["a:7", 2, 9],
        ),
        (
            "protected constructor() {}",
            "private constructor() {}",
            "is now private",
            ["a:7", 2, 5, 8, 9],
        ),
        # With another change, the calls inside may break too.
        (
            "",
            "private constructor(x: number) {}",
            "is now private",
            ["a:4", "a:7", 2, 5, 8, 9],
        ),
        ("private constructor() {}", "constructor() {}", None, []),
        ("private constructor() {}", "protected constructor() {}", None, []),
        ("private constructor() {}", "", None, []),
        ("", "public constructor() {}", None, []),
    ],
)
def test_who_may_call_a_constructor(
    old: str,
    new: str,
    what: str | None,
    places: list[str | int],
) -> None:
    impact = change_of(ACCESS.format(old), ACCESS.format(new), USERS)
    expected = [
        f"src/{place.replace(':', '.ts:')}"
        if isinstance(place, str)
        else f"src/b.ts:{place}"
        for place in places
    ]

    assert shown(impact.items) == (
        [] if what is None else [("S.constructor", what, expected)]
    )


def test_a_constructor_that_goes_leaves_a_protected_one() -> None:
    base = "export class A {{ protected constructor() {{}} }}\n"
    text = base + "export class S extends A {{ {} }}\n"

    impact = change_of(
        text.format("constructor() { super() }"),
        text.format(""),
        f"{NEW}new S()\n",
    )

    assert listed(impact) == [("S.constructor", "is now protected", [2])]


def test_a_namespace_of_the_same_name_is_not_in_the_class() -> None:
    text = (
        "export class S {{ {} }}\n"
        "export namespace S {{\n"
        "  export const one = new S()\n"
        "}}\n"
    )

    impact = change_of(
        text.format(""),
        text.format("private constructor() {}"),
        "",
    )

    assert listed(impact) == [("S.constructor", "is now private", [3])]


def test_the_type_parameters_of_a_class_that_stayed() -> None:
    text = "export class S<T> {{ v?: T; {} }}\n"
    calls = f"{NEW}new S<number>()\n"
    own = text.format("constructor(x?: T) {}")
    other = own.replace("<T>", "<T, U>")

    assert listed(change_of(text.format(""), own, calls)) == []
    assert [
        lines for _, _, lines in listed(change_of(text.format(""), other, calls))
    ] == [[2]]


SUBCLASSES = """\
import { S } from "./a"
export class Q extends S {
  constructor(x: boolean) {
    if (x) super()
    else super()
  }
  static make() {
    return new S()
  }
}
export namespace Q {
  export const one = new S()
}
export class R extends Q {
  static make = () => new S()
}
export class Other implements S {
  static make() {
    return new S()
  }
}
export class B extends S {
  static make() {
    return new B()
  }
}
export class C extends B {
}
export function local() {
  return class extends S {}
}
"""


@pytest.mark.parametrize(
    ("access", "lines"),
    [
        # A subclass may use ``new``, also one further below.
        ("protected", [12, 19]),
        # Each class that extends it is broken, and listed once.
        ("private", [4, 8, 12, 15, 19, 22, 24, 27, 30]),
    ],
)
def test_a_constructor_closed_to_subclasses(
    access: str,
    lines: list[int],
) -> None:
    impact = impact_of(
        {
            "src/a.ts": "export class S { constructor() {} }\n",
            "src/b.ts": SUBCLASSES,
        },
        {"src/a.ts": f"export class S {{ {access} constructor() {{}} }}\n"},
        places_per_item=None,
    )

    [(_, what, found)] = listed(impact)

    assert what == f"is now {access}"
    assert sorted(found) == lines


API = "export const api = { get(a) { return a; }, put() {} }%s;\n"
USES_API = 'import { api } from "./a"\napi.get(1);\napi.put();\n'


@pytest.mark.parametrize(
    "new",
    [
        "export const api = createApi({ put() {} });\n",
        "export const api = Object.freeze({ put() {} });\n",
        "export const api = { ...base, put() {} };\n",
        "export const api = { put() {}, ...base };\n",
        "const real = make();\nexport const api: Real = real;\n",
        "export const api = cond ? { put() {} } : mock;\n",
        "export const api = { put() {}, [key]() {} };\n",
        "export const api = { put() {}, [key]: 1 };\n",
        'export const api = { put() {}, ["get"]: run };\n',
    ],
)
def test_an_object_made_in_another_way_may_have_its_members(new: str) -> None:
    assert listed(change_of(API % "", new, USES_API)) == []


@pytest.mark.parametrize(
    "new",
    [
        "export const api = { put() {} };\n",
        "export const api = { put() {} } as const;\n",
        "export const api = { put() {} } satisfies Api;\n",
        "export const api: Api = ({ put, /* no get */ 1: 2, 'a-b': 3 });\n",
        "export const api = { put() {}, get size() { return 1; } };\n",
    ],
)
def test_a_member_taken_out_of_an_object_is_removed(new: str) -> None:
    assert listed(change_of(API % "", new, USES_API)) == [
        ("api.get", "was removed", [2]),
    ]


def test_an_object_that_was_made_in_another_way_before() -> None:
    old = API.replace("{ get", "{ ...base, get") % ""

    assert listed(
        change_of(old, "export const api = { put() {} };\n", USES_API),
    ) == [("api.get", "was removed", [2])]
