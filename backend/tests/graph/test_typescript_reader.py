"""Tests for reading TypeScript and JavaScript into definitions and imports."""

import subprocess
import sys
import textwrap
import time
from concurrent.futures import ThreadPoolExecutor

import pytest

from app.graph import typescript_reader
from app.graph.syntax import (
    Definition,
    FileSyntax,
    ImportRef,
    Parameter,
    Unreadable,
)
from app.graph.typescript_reader import (
    ParserUnavailable,
    read_typescript,
    syntax_tree,
)


def read(source: str, path: str = "src/mod.ts") -> FileSyntax:
    return read_typescript(path, textwrap.dedent(source).lstrip("\n"))


def definition(syntax: FileSyntax, qualified_name: str) -> Definition:
    (found,) = (
        item
        for item in syntax.definitions
        if item.qualified_name == qualified_name
    )

    return found


def names(syntax: FileSyntax) -> list[tuple[str, str]]:
    return [(item.qualified_name, item.kind) for item in syntax.definitions]


def imported(
    syntax: FileSyntax,
) -> list[tuple[str, str | None, str | None, bool]]:
    return [
        (item.module, item.name, item.alias, item.is_reexport)
        for item in syntax.imports
    ]


# --- definitions ---------------------------------------------------------


def test_function_with_every_kind_of_parameter() -> None:
    syntax = read(
        """
        export async function f(
          this: Window,
          a: string,
          b?: number,
          { c, d }: Props,
          [e] = [1],
          g = 2,
          ...rest: string[]
        ) {}
        """,
    )

    assert syntax.language == "typescript"
    assert syntax.path == "src/mod.ts"
    assert syntax.definitions == (
        Definition(
            name="f",
            qualified_name="f",
            kind="function",
            line=1,
            end_line=9,
            parameters=(
                Parameter("a", "positional", True),
                Parameter("b", "positional", False),
                Parameter("{3}", "positional", True),
                Parameter("{4}", "positional", False),
                Parameter("g", "positional", False),
                Parameter("rest", "args", False),
            ),
            is_async=True,
        ),
    )


def test_generator_and_declared_functions() -> None:
    syntax = read(
        """
        function* steps(a) {}
        export declare function outside(a: number): void;
        """,
    )

    assert names(syntax) == [("steps", "function"), ("outside", "function")]
    assert definition(syntax, "outside").parameters == (
        Parameter("a", "positional", True),
    )
    assert syntax.exports == (("outside", "outside"),)


def test_overloads_are_all_kept_and_exported_once() -> None:
    syntax = read(
        """
        export function f(a: string): void;
        export function f(a: string, b?: number): void {}
        """,
    )

    assert [(item.name, item.line) for item in syntax.definitions] == [
        ("f", 1),
        ("f", 2),
    ]
    assert syntax.exports == (("f", "f"),)


def test_class_with_its_methods() -> None:
    syntax = read(
        """
        @Injectable()
        export class Service extends Base {
          size = 1;
          constructor(private readonly db: Db, limit = 5) { super(); }
          @Get("/x") // a comment between
          async load(id: string) {
            function inner() {}
          }
          static of() {}
          #secret() {}
          "quoted name"() {}
          [computed]() {}
          onClick = (event: Event) => {};
        }
        """,
    )

    assert names(syntax) == [
        ("Service", "class"),
        ("Service.constructor", "method"),
        ("Service.load", "method"),
        ("Service.of", "method"),
        ("Service.#secret", "method"),
        ("Service.quoted name", "method"),
        ("Service.onClick", "method"),
    ]

    service = definition(syntax, "Service")

    assert (service.line, service.end_line) == (1, 14)
    assert service.parameters is None

    assert definition(syntax, "Service.constructor").parameters == (
        Parameter("db", "positional", True),
        Parameter("limit", "positional", False),
    )

    load = definition(syntax, "Service.load")

    assert (load.name, load.line, load.end_line) == ("load", 5, 8)
    assert load.is_async
    assert load.called_by is None
    assert definition(syntax, "Service.onClick").parameters == (
        Parameter("event", "positional", True),
    )


def test_abstract_class() -> None:
    syntax = read(
        """
        abstract class Shape {
          abstract area(unit: string): number;
        }
        """,
    )

    assert names(syntax) == [("Shape", "class"), ("Shape.area", "method")]


def test_interfaces_types_enums_and_namespaces_are_values() -> None:
    syntax = read(
        """
        export interface User { name: string }
        export type Id = string;
        export const enum Color { Red }
        namespace Tools { export function hidden() {} }
        declare module "other" { export const hidden: number }
        """,
    )

    assert names(syntax) == [
        ("User", "value"),
        ("Id", "value"),
        ("Color", "value"),
        ("Tools", "value"),
    ]
    assert syntax.exports == (("User", "User"), ("Id", "Id"), ("Color", "Color"))


def test_variables_and_the_functions_they_hold() -> None:
    syntax = read(
        """
        const limit = 5;
        let later: string;
        var arrow = async x => x, plain = function (a, b) {};
        const wrapped = ((a?: number) => a) as Handler;
        const called = useCallback((a) => a, []);
        """,
    )

    assert names(syntax) == [
        ("limit", "value"),
        ("later", "value"),
        ("arrow", "function"),
        ("plain", "function"),
        ("wrapped", "function"),
        ("called", "value"),
    ]
    assert definition(syntax, "limit").parameters is None
    assert definition(syntax, "arrow").is_async
    assert definition(syntax, "arrow").parameters == (
        Parameter("x", "positional", True),
    )
    assert definition(syntax, "wrapped").parameters == (
        Parameter("a", "positional", False),
    )


def test_destructured_variables_define_each_name() -> None:
    syntax = read(
        """
        export const { a, b: { c }, d = other, ...rest } = make();
        const [e, , f = fallback] = list;
        """,
    )

    assert [item.name for item in syntax.definitions] == [
        "a",
        "c",
        "d",
        "rest",
        "e",
        "f",
    ]
    assert [name for name, _ in syntax.exports] == ["a", "c", "d", "rest"]


def test_members_of_a_top_level_object() -> None:
    syntax = read(
        """
        export const api = {
          readFile: async (path: string) => path,
          remove(path: string) {},
          base: "/api",
          shared,
          "with-dash": 1,
          nested: { deep() {} },
          [computed]: 1,
          ...others,
        } as const;
        """,
    )

    assert names(syntax) == [
        ("api", "value"),
        ("api.readFile", "method"),
        ("api.remove", "method"),
        ("api.base", "value"),
        ("api.shared", "value"),
        ("api.with-dash", "value"),
        ("api.nested", "value"),
    ]

    read_file = definition(syntax, "api.readFile")

    assert (read_file.name, read_file.line) == ("readFile", 2)
    assert read_file.is_async
    assert read_file.parameters == (Parameter("path", "positional", True),)
    assert syntax.exports == (("api", "api"),)


# --- exports -------------------------------------------------------------


def test_export_clause_gives_exported_name_then_local_name() -> None:
    syntax = read(
        """
        const a = 1, c = 2, d = 3;
        export { a as b, c, d as default };
        """,
    )

    assert syntax.exports == (("b", "a"), ("c", "c"), ("default", "d"))
    assert syntax.imports == ()


@pytest.mark.parametrize(
    ("source", "exports", "definitions"),
    [
        ("export default App;", ("default", "App"), []),
        ("export default /* c */ (App as View);", ("default", "App"), []),
        (
            "export default function App() {}",
            ("default", "App"),
            [("App", "function")],
        ),
        (
            "export default class App { run() {} }",
            ("default", "App"),
            [("App", "class"), ("App.run", "method")],
        ),
        (
            "export default interface Props {}",
            ("default", "Props"),
            [("Props", "value")],
        ),
        (
            "export default function () {}",
            ("default", "default"),
            [("default", "function")],
        ),
        (
            "export default (a) => a;",
            ("default", "default"),
            [("default", "function")],
        ),
        (
            "export default class { run() {} }",
            ("default", "default"),
            [("default", "class"), ("default.run", "method")],
        ),
        (
            "export default { run() {} };",
            ("default", "default"),
            [("default", "value"), ("default.run", "method")],
        ),
        (
            "export default memo(App);",
            ("default", "default"),
            [("default", "value")],
        ),
    ],
)
def test_default_exports(
    source: str,
    exports: tuple[str, str],
    definitions: list[tuple[str, str]],
) -> None:
    syntax = read(source)

    assert syntax.exports == (exports,)
    assert names(syntax) == definitions


# --- imports -------------------------------------------------------------


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        ('import x from "m";', [("m", "default", "x", False)]),
        ('import * as n from "m";', [("m", "*", "n", False)]),
        ('import "m";', [("m", None, None, False)]),
        ('import {} from "m";', [("m", None, None, False)]),
        (
            "import { a, b as c } from '../m';",
            [("../m", "a", None, False), ("../m", "b", "c", False)],
        ),
        (
            'import x, { a } from "m";',
            [("m", "default", "x", False), ("m", "a", None, False)],
        ),
        ('import type { T } from "m";', [("m", "T", None, False)]),
        ('import { type T as U } from "m";', [("m", "T", "U", False)]),
        ('import fs = require("m");', [("m", None, "fs", False)]),
        ('import { "a-b" as c } from "m";', [("m", "a-b", "c", False)]),
        (
            'export { a, b as c } from "m";',
            [("m", "a", None, True), ("m", "b", "c", True)],
        ),
        ('export type { T } from "m";', [("m", "T", None, True)]),
        ('export { default } from "m";', [("m", "default", None, True)]),
        ('export * from "m";', [("m", "*", None, True)]),
        ('export * as n from "m";', [("m", "*", "n", True)]),
        ('const a = require("m");', [("m", None, None, False)]),
        ("const a = require(`m`);", [("m", None, None, False)]),
        ('lazy(() => import("m"));', [("m", None, None, False)]),
        (
            'import(/* webpackChunkName: "chunk" */ "m");',
            [("m", None, None, False)],
        ),
        ('let a: import("m").T;', [("m", None, None, False)]),
        ('import(("m"));', [("m", None, None, False)]),
        ('import("m" as string);', [("m", None, None, False)]),
        ('require("m" as string);', [("m", None, None, False)]),
        ('(require)("m");', [("m", None, None, False)]),
        ('require!("m");', [("m", None, None, False)]),
        ('(require as any)("m");', [("m", None, None, False)]),
        # Not fixed strings, or not an import.
        ("require(name); import(`m/${name}`); import(name);", []),
        ('api.require("m"); load("m"); require();', []),
        ('import x from "";', []),
    ],
)
def test_import_forms(
    source: str,
    expected: list[tuple[str, str | None, str | None, bool]],
) -> None:
    syntax = read(source)

    assert imported(syntax) == expected
    assert syntax.exports == ()
    assert not syntax.partly_read


@pytest.mark.parametrize(
    ("source", "module"),
    [
        (r'import a from "./\u0066oo";', "./foo"),
        (r'import a from "./\u{66}oo";', "./foo"),
        (r'require("\x6d");', "m"),
        (r"import(`\x6d`);", "m"),
        (r"import 'it\'s\-\\';", "it's-\\"),
        ('import "a\\\nb";', "ab"),
        (r'import "\ud83d\ude00";', "\U0001f600"),
    ],
)
def test_escapes_in_module_names_are_decoded(
    source: str,
    module: str,
) -> None:
    assert [item.module for item in read(source).imports] == [module]


@pytest.mark.parametrize(
    "escape",
    [r"\x6", r"\u12", r"\u{}", r"\u{ffffffffff}", r"\ud800", r"\u{", "\\"],
)
def test_bad_escape_does_not_raise(escape: str) -> None:
    for item in read(f'import "m{escape}";\nimport "n";').imports:
        item.module.encode("utf-8")


ATTRIBUTES = 'with { type: "json" }'


@pytest.mark.parametrize("path", ["src/a.ts", "src/a.tsx"])
@pytest.mark.parametrize("end", [";\n", "\n"])
@pytest.mark.parametrize(
    "after",
    ["", 'import { k } from "k";', "const k = 1;", 'export { k } from "k";'],
)
@pytest.mark.parametrize(
    ("clause", "expected"),
    [
        ("{ default as z }", [("./c.json", "default", "z", True)]),
        (
            "{ a, b as c }",
            [("./c.json", "a", None, True), ("./c.json", "b", "c", True)],
        ),
        ("*", [("./c.json", "*", None, True)]),
        ("* as q", [("./c.json", "*", "q", True)]),
        ("type { A }", [("./c.json", "A", None, True)]),
    ],
)
def test_reexports_with_attributes(
    path: str,
    end: str,
    after: str,
    clause: str,
    expected: list[tuple[str, str | None, str | None, bool]],
) -> None:
    """The grammar knows attributes on imports, not on re-exports."""

    syntax = read(
        f'export {clause} from "./c.json" {ATTRIBUTES}{end}{after}',
        path=path,
    )

    assert imported(syntax) == expected + imported(read(after))
    assert syntax.exports == ()


def test_attribute_value_is_not_an_export() -> None:
    syntax = read(
        'export type { A } from "m" with { "resolution-mode": "import" };',
    )

    assert imported(syntax) == [("m", "A", None, True)]
    assert syntax.exports == ()


def test_exported_import_require() -> None:
    syntax = read('export import y = require("n");\nconst a = 1;')

    assert imported(syntax) == [("n", None, "y", False)]


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        (
            'foo(\nimport { a } from "n";\nimport b from "k";',
            [("n", None, 2), ("k", "default", 3)],
        ),
        (
            "<<<<<<< HEAD\n"
            'import { a } from "a";\n'
            "=======\n"
            'import { b } from "b";\n'
            ">>>>>>> other\n"
            'import { c } from "c";',
            [("a", None, 2), ("b", "b", 4), ("c", "c", 6)],
        ),
        (
            'import {b, from "n"\nimport c from "d"',
            [("n", None, 1), ("d", None, 2)],
        ),
        (
            "const A = () => <p>Tom & Jerry&nbsp;x</p>;\n"
            'import "q";\nimport "r";',
            [("q", None, 2), ("r", None, 3)],
        ),
        ('interface A extends import("n").Q {}', [("n", None, 1)]),
        ('foo(\nexport * from "n";', [("n", "*", 2)]),
    ],
)
def test_imports_near_a_mistake_are_found(
    source: str,
    expected: list[tuple[str, str | None, int]],
) -> None:
    syntax = read(source, path="src/a.tsx")

    assert syntax.partly_read
    assert [
        (item.module, item.name, item.line) for item in syntax.imports
    ] == expected


@pytest.mark.parametrize(
    ("source", "line"),
    [
        ('export { a };\nconst x = require("n"\nconst y = 1;', 2),
        ('export { a, b };\ninterface A extends import("n").Q {}', 2),
        (
            "const a=1;\nexport { a };\n\nclass Z {}\nconst q = 5;\n"
            'interface A extends import("n").Q {}',
            6,
        ),
        ('export { a }\ninterface A extends import("n").Q {}', 2),
        ('foo(\nexport { a }\nimport { b, from "n"', 3),
    ],
)
def test_names_of_an_earlier_export_do_not_reach_an_import(
    source: str,
    line: int,
) -> None:
    syntax = read(source)

    assert [
        (item.module, item.name, item.line, item.is_reexport)
        for item in syntax.imports
    ] == [("n", None, line, False)]


@pytest.mark.parametrize(
    ("before", "repeated", "after"),
    [
        ("foo(\n", 'import { a } from "m";\n', ""),
        ("", 'require("m");\n', "foo("),
        ("foo(\nimport {\n", "a,\n", '} from "m";'),
        ("foo(\n", "import ", ""),
        ("foo(\n", 'const a = <p>A & B&nbsp;</p>; it\'s\n', ""),
    ],
    ids=["imports", "requires", "names", "one line", "elements"],
)
def test_time_for_a_damaged_file_grows_with_its_size(
    before: str,
    repeated: str,
    after: str,
) -> None:
    def seconds(times: int) -> float:
        source = before + repeated * times + after

        taken = []

        for _ in range(3):
            start = time.perf_counter()

            read_typescript("a.tsx", source)

            taken.append(time.perf_counter() - start)

        return min(taken)

    # Eight times the text: about 8 times as long, or 64 if quadratic.
    assert seconds(8_000) < 30 * seconds(1_000)


@pytest.mark.parametrize(
    "hidden",
    [
        '// import "no";',
        '/*\nimport "no";\n*/',
        "const a = 'import \"no\"';",
        'const a = `\nimport "no";\nrequire("no")`;',
        'const a = /import "no"/;',
        'const a = <p>\nimport "no" and require("no")\n</p>;',
        # Damaged text of an element, and what never closes.
        'const a = <p>A & B&nbsp;\nimport { b, from "no" & c</p>;',
        'const a = <><b>x</b> A & B&nbsp;\nimport { b, from "no" & c</>;',
        'const a = /* open\nimport "no";',
        'const a = b`c;\nconst d = `\nrequire("no"\nimport { e, from "no"\n`;',
        'load.require("no"); x.import("no"); Array.from "no";',
    ],
)
def test_text_near_a_mistake_is_not_an_import(hidden: str) -> None:
    source = f'import "yes";\nfoo(\n{hidden}\n'

    syntax = read(source, path="src/a.tsx")

    assert syntax.partly_read
    assert imported(syntax) == [("yes", None, None, False)]


def test_import_lines_and_order() -> None:
    syntax = read(
        """
        function f() {
          return require("late");
        }
        import {
          a,
          b,
        } from "m";
        """,
    )

    assert syntax.imports == (
        ImportRef("late", 0, None, None, 2, 2, binds=False),
        ImportRef("m", 0, "a", None, 5, 7),
        ImportRef("m", 0, "b", None, 6, 7),
    )


def test_commonjs_file() -> None:
    syntax = read(
        """
        #!/usr/bin/env node
        const { join } = require("node:path");
        function run(a) {}
        module.exports = { run };
        """,
        path="scripts/run.cjs",
    )

    assert imported(syntax) == [("node:path", None, None, False)]
    assert names(syntax) == [("join", "value"), ("run", "function")]
    assert not syntax.partly_read


# --- grammars, damage and limits -----------------------------------------


@pytest.mark.parametrize("ending", ["tsx", "js", "jsx", "mjs", "cjs"])
def test_jsx_is_read(ending: str) -> None:
    syntax = read(
        """
        import { Row } from "./row";
        export const List = ({ rows }) => <ul>{rows.map(r => <Row {...r} />)}</ul>;
        """,
        path=f"src/list.{ending}",
    )

    assert not syntax.partly_read
    assert imported(syntax) == [("./row", "Row", None, False)]
    assert definition(syntax, "List").parameters == (
        Parameter("{1}", "positional", True),
    )


@pytest.mark.parametrize("ending", ["ts", "mts", "cts"])
def test_typescript_files_allow_angle_bracket_casts(ending: str) -> None:
    syntax = read("const a = <Handler>((b) => b);", path=f"src/a.{ending}")

    assert not syntax.partly_read
    assert names(syntax) == [("a", "function")]


def test_typeof_import_as_type_argument_is_partly_read() -> None:
    """The grammar cannot read this call; the other imports are kept."""

    syntax = read(
        """
        import { vi } from "vitest";
        const real = await original<typeof import("./api")>();
        import { api } from "./api";
        """,
    )

    assert syntax.partly_read
    assert imported(syntax) == [
        ("vitest", "vi", None, False),
        ("./api", None, None, False),
        ("./api", "api", None, False),
    ]


def test_broken_code_keeps_what_can_be_read() -> None:
    syntax = read(
        """
        import { a } from "m";
        function f() {}
        const = = ;
        }}}
        """,
    )

    assert syntax.partly_read
    assert imported(syntax) == [("m", "a", None, False)]
    assert ("f", "function") in names(syntax)


def test_non_ascii_text_keeps_line_numbers() -> None:
    syntax = read(
        """
        const größe = "日本語 🎉"; // é
        /* ü
           🎉 */ import { ñ } from "./größe";
        """,
    )

    assert syntax.imports == (
        ImportRef("./größe", 0, "ñ", None, 3, 3),
    )
    assert definition(syntax, "größe").line == 1


def test_byte_order_mark_windows_lines_and_lone_surrogate() -> None:
    syntax = read_typescript(
        "a.ts",
        '\ufeffimport "a";\r\nconst s = "\ud800";\r\nimport "b";\r\n',
    )

    assert [(item.module, item.line) for item in syntax.imports] == [
        ("a", 1),
        ("b", 3),
    ]
    assert not syntax.partly_read


def test_lone_carriage_returns_end_lines() -> None:
    syntax = read_typescript(
        "a.ts",
        '// first\rimport "a";\r\nconst b = 1;\rimport "c";\r',
    )

    assert [(item.module, item.line) for item in syntax.imports] == [
        ("a", 2),
        ("c", 4),
    ]
    assert definition(syntax, "b").line == 3


def test_empty_file() -> None:
    assert read("") == FileSyntax("src/mod.ts", "typescript", (), (), ())


@pytest.mark.parametrize(
    "nested",
    [
        "(" * 50_000 + "1" + ")" * 50_000,
        "x => " * 50_000 + "1",
        "a" + ".b" * 50_000,
        "[" * 50_000 + "]" * 50_000,
    ],
    ids=["parentheses", "arrows", "members", "arrays"],
)
def test_deep_nesting_loses_nothing(nested: str) -> None:
    syntax = read(f'import "m";\nconst deep = {nested};\nfunction f() {{}}\n')

    assert not syntax.partly_read
    assert [item.name for item in syntax.definitions] == ["deep", "f"]
    assert imported(syntax) == [("m", None, None, False)]


def test_deeply_repeated_declare_does_not_raise() -> None:
    syntax = read("declare " * 50_000 + 'const a: 1;\nimport "m";\n')

    assert imported(syntax) == [("m", None, None, False)]


def test_very_large_file() -> None:
    lines = 50_000

    syntax = read("const a = f(1, [2]);\n" * lines + 'import "m";\n')

    assert len(syntax.definitions) == lines
    assert syntax.imports[0].line == lines + 1


def test_many_threads_read_the_same_as_one() -> None:
    sources = [
        f'import {{ a{n} }} from "m{n}";\nexport const b{n} = (c) => c;\n' * 50
        for n in range(40)
    ]

    alone = [read(source) for source in sources]

    with ThreadPoolExecutor(8) as pool:
        together = list(pool.map(read, sources))

    assert together == alone


# --- the parser itself ---------------------------------------------------


@pytest.mark.parametrize("module", ["tree_sitter", "tree_sitter_typescript"])
def test_missing_library(
    monkeypatch: pytest.MonkeyPatch,
    module: str,
) -> None:
    monkeypatch.setitem(sys.modules, module, None)

    with pytest.raises(ParserUnavailable):
        read("const a = 1;")

    with pytest.raises(ParserUnavailable):
        syntax_tree("a.ts", "const a = 1;")


def test_grammar_that_does_not_load(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import tree_sitter_typescript

    monkeypatch.setattr(
        tree_sitter_typescript,
        "language_typescript",
        lambda: object(),
    )

    with pytest.raises(ParserUnavailable):
        read("const a = 1;")


def test_syntax_tree_is_the_parsed_file() -> None:
    tree = syntax_tree("a.tsx", "const a = <b />;")

    assert tree.root_node.type == "program"
    assert not tree.root_node.has_error


def test_importing_the_reader_does_not_load_the_parser() -> None:
    result = subprocess.run(
        [
            sys.executable,
            "-c",
            "import sys, app.graph.typescript_reader;"
            "print([m for m in sys.modules if m.startswith('tree_sitter')])",
        ],
        capture_output=True,
        text=True,
        check=True,
    )

    assert result.stdout.strip() == "[]"


def test_a_file_that_takes_the_parser_too_long_is_unreadable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(typescript_reader, "_PARSE_SECONDS", 0.05)

    with pytest.raises(Unreadable, match="takes too long to read"):
        read_typescript("a.tsx", "a < b > (c\n" * 8_000)

    # The next one is read as ever.
    assert read_typescript("a.ts", "export const a = 1").exports == (("a", "a"),)


def test_text_longer_than_what_the_parser_asks_for_at_once() -> None:
    """Also where a character of several bytes stands on the border."""

    for shift in range(3):
        name = "größe" * 100
        text = f"{' ' * shift}{'é' * 40_000}\n".replace("é", "/*é*/")
        syntax = read_typescript("a.ts", f'{text}import {{ {name} }} from "./größe"\n')

        assert not syntax.partly_read
        assert [(ref.module, ref.name) for ref in syntax.imports] == [
            ("./größe", name),
        ]


@pytest.mark.parametrize("inner", ["<Foo />", "<Box />", "<Box a={() => b} c='/>' d={{ e: 1 }} />", "<Box></Box>"])
def test_a_damaged_element_ends_where_its_own_tag_closes(inner: str) -> None:
    text = f'if (a <Box>{inner}</Box>\nimport q from "./q"\nfunction ( {{\n'

    syntax = read_typescript("a.tsx", text)

    assert syntax.partly_read
    assert [ref.module for ref in syntax.imports] == ["./q"]


def test_many_tags_that_never_end_are_read_in_time_that_grows_evenly() -> None:
    text = "if (a <Box>" + "<Box a={ '" * 50_000 + "</Box>\nfunction ( {\n"

    started = time.process_time()
    read_typescript("a.tsx", text)

    assert time.process_time() - started < 20


@pytest.mark.parametrize("between", ["; ", ";\n"])
def test_an_import_before_the_first_backtick_counts(between: str) -> None:
    text = f'let x = {{,\nexport * from "./a"{between}const s = `x`;\nexport * from "./b"\n'

    syntax = read_typescript("a.ts", text)

    assert syntax.partly_read
    assert [ref.module for ref in syntax.imports] == ["./a"]
