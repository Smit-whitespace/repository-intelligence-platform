"""Tests for following TypeScript imports to files of the project."""

import json
import textwrap
from collections.abc import Iterable, Mapping
from pathlib import Path

import pytest

from app.graph import typescript_paths
from app.graph.aliases import load_aliases
from app.graph.python_reader import read_python
from app.graph.resolver import (
    ImportEdge,
    NotFollowed,
    Resolved,
    Resolver,
)
from app.graph.syntax import FileSyntax
from app.graph.typescript_reader import read_typescript

REPOSITORY = Path(__file__).parents[3]
CODE = (".ts", ".tsx", ".js", ".jsx", ".mts", ".cts", ".mjs", ".cjs")


class Project:
    """A made-up tree that records which files the resolver reads."""

    def __init__(
        self,
        files: Mapping[str, str] | Iterable[str],
        unreadable: Iterable[str] = (),
        options: Mapping[str, object] | None = None,
    ) -> None:
        self.files = (
            dict(files)
            if isinstance(files, Mapping)
            else dict.fromkeys(files, "")
        )
        self.unreadable = set(unreadable)
        self.reads: list[str] = []

        if options is not None:
            self.files["tsconfig.json"] = json.dumps({"compilerOptions": options})

        self.resolver = Resolver(
            self.files,
            self.read,
            None if options is None else load_aliases(self.files, self.files.get),
        )

    def read(self, path: str) -> FileSyntax | None:
        self.reads.append(path)

        if path in self.unreadable:
            return None

        return read_typescript(path, textwrap.dedent(self.files[path]))

    def resolve(self, path: str, source: str) -> Resolved:
        return self.resolver.resolve(
            read_typescript(path, textwrap.dedent(source).lstrip("\n")),
        )

    def targets(self, path: str, source: str) -> list[str]:
        """The targets of an import that must be followed completely."""

        resolved = self.resolve(path, source)

        assert resolved.not_followed == ()

        return [edge.target for edge in resolved.edges]


NOTHING = Resolved(edges=(), not_followed=())


def missing(*modules: str) -> Resolved:
    """One import a line in a.ts, none of them followed."""

    return Resolved(
        edges=(),
        not_followed=tuple(
            NotFollowed("a.ts", line, f'"{module}"')
            for line, module in enumerate(modules, start=1)
        ),
    )


# Relative paths and endings


def test_each_name_gives_an_edge_with_its_own_line() -> None:
    project = Project(["src/lib/x.ts"])

    resolved = project.resolve(
        "src/main.tsx",
        """
        import main, {
          type A,
          b as c,
        } from "./lib/x"
        """,
    )

    assert resolved == Resolved(
        edges=(
            ImportEdge("src/main.tsx", "src/lib/x.ts", "default", 1, 4),
            ImportEdge("src/main.tsx", "src/lib/x.ts", "A", 2, 4),
            ImportEdge("src/main.tsx", "src/lib/x.ts", "b", 3, 4),
        ),
        not_followed=(),
    )


@pytest.mark.parametrize(
    "source",
    [
        'import "./x"',
        'import * as x from "./x"',
        'import type { X } from "./x"',
        'import x = require("./x")',
        'const x = require("./x")',
        'const X = lazy(() => import("./x"))',
        'export * from "./x"',
        'export * as x from "./x"',
        'export { x } from "./x"',
    ],
)
def test_every_form_of_import(source: str) -> None:
    assert Project(["x.ts"]).targets("a.ts", source) == ["x.ts"]


def test_the_order_of_endings() -> None:
    endings = [".ts", ".tsx", ".d.ts", ".js", ".jsx", ".mts", ".cts", ".mjs", ".cjs"]
    order = [
        "x",
        *(f"x{ending}" for ending in endings),
        *(f"x/index{ending}" for ending in endings),
    ]

    for position, expected in enumerate(order):
        project = Project(order[position:])

        assert project.targets("a.ts", 'import "./x"') == [expected]


@pytest.mark.parametrize(
    ("module", "order"),
    [
        ("./x.js", ["x.ts", "x.tsx", "x.d.ts", "x.js", "x.jsx", "x.js.ts"]),
        ("./x.jsx", ["x.tsx", "x.ts", "x.d.ts", "x.jsx", "x.js"]),
        ("./x.mjs", ["x.mts", "x.d.mts", "x.mjs"]),
        ("./x.cjs", ["x.cts", "x.d.cts", "x.cjs"]),
        ("./x.ts", ["x.ts", "x.ts.ts", "x.ts/index.ts"]),
        ("./x.config", ["x.config.ts", "x.config/index.ts"]),
    ],
)
def test_a_written_ending(module: str, order: list[str]) -> None:
    for position, expected in enumerate(order):
        project = Project(order[position:])

        assert project.targets("a.ts", f'import "{module}"') == [expected]


def test_other_files_are_found_as_written() -> None:
    project = Project(["Logo.vue", "css/style.css", "data.json"])

    assert project.targets(
        "src/a.ts",
        """
        import Logo from "../Logo.vue"
        import "../css/style.css"
        import data from "../data.json"
        """,
    ) == ["Logo.vue", "css/style.css", "data.json"]
    assert project.reads == []


def test_missing_files_are_listed_stylesheets_included() -> None:
    source = 'import "./gone"\nimport "./gone.css"\nimport "../b"\nimport ".\\\\b"\n'

    assert Project(["b.ts"]).resolve("a.ts", source) == missing(
        "./gone",
        "./gone.css",
        "../b",
        ".\\b",
    )


def test_a_missing_module_is_listed_once_per_statement() -> None:
    resolved = Project([]).resolve(
        "a.ts",
        'import {\n  a,\n  b,\n} from "./gone"\nimport { c } from "./gone"\n',
    )

    assert resolved.not_followed == (
        NotFollowed("a.ts", 2, '"./gone"'),
        NotFollowed("a.ts", 5, '"./gone"'),
    )


def test_folders_meant_by_dots_and_slashes() -> None:
    project = Project(["index.ts", "lib/index.ts", "lib.ts", "lib/sub/index.ts"])

    assert project.targets("lib/a.ts", 'import "."') == ["lib/index.ts"]
    assert project.targets("lib/a.ts", 'import "./"') == ["lib/index.ts"]
    assert project.targets("lib/a.ts", 'import ".."') == ["index.ts"]
    assert project.targets("lib/sub/a.ts", 'import ".."') == ["lib/index.ts"]
    assert project.targets("a.ts", 'import "./lib/"') == ["lib/index.ts"]
    assert project.targets("a.ts", 'import "./lib"') == ["lib.ts"]


@pytest.mark.parametrize(
    "module",
    [
        "./x.svg?raw",
        "./x.svg?url&inline",
        "raw-loader!./x.svg",
        "!!file-loader?name=a!./x.svg",
        "@/x.svg?raw",
    ],
)
def test_queries_and_loaders_are_left_out(module: str) -> None:
    project = Project(["x.svg"], options={"paths": {"@/*": ["./*"]}})

    assert project.targets("a.ts", f'import "{module}"') == ["x.svg"]


def test_a_missing_file_with_a_query_is_listed_as_written() -> None:
    assert Project([]).resolve(
        "a.ts",
        'import "./x.svg?raw"\nimport "raw-loader!./x"',
    ) == missing("./x.svg?raw", "raw-loader!./x")


def test_packages_give_nothing() -> None:
    project = Project(["react.ts", "src/react.ts", "src/fs.ts"])

    assert project.resolve(
        "src/a.ts",
        """
        import React from "react"
        import "react-dom/client"
        import fs from "node:fs"
        import "virtual:pwa?x"
        import "https://esm.sh/react"
        import "@/lib/x"
        """,
    ) == NOTHING


def test_an_import_from_the_top_folder_is_listed() -> None:
    assert Project(["src/x.ts"]).resolve(
        "a.ts",
        'import "/src/x"\nimport "//cdn.example/x.js"',
    ) == missing("/src/x")


def test_packages_of_the_repository_are_listed() -> None:
    project = Project(
        {
            "packages/ui/package.json": '{"name": "@org/ui", "main": "index.ts"}',
            "packages/ui/index.ts": "export const A = 1",
            "package.json": '{"imports": {"#x": "./x.ts"}}',
            "x.ts": "",
        },
        options={},
    )

    assert project.resolve(
        "a.ts",
        'import { A } from "@org/ui"\nimport "#x"\nimport "react"\nimport "#y"',
    ) == missing("@org/ui", "#x")


def test_a_file_does_not_import_itself() -> None:
    project = Project({"index.ts": 'import { a } from "."'})

    assert project.resolve("index.ts", 'import { a } from "."') == NOTHING


# Languages


def test_languages_do_not_cross() -> None:
    project = Project(["x.py", "y.py", "y.ts", "z/__init__.py"])

    assert project.resolve(
        "a.ts",
        'import "./x"\nimport "./x.py"\nimport "./z"',
    ) == missing("./x", "./x.py", "./z")
    assert project.targets("a.ts", 'import "./y"') == ["y.ts"]


def test_one_resolver_follows_both_languages() -> None:
    files = {
        "pkg/__init__.py": "from .x import A",
        "pkg/x.py": "class A: ...",
        "pkg/index.ts": 'export { A } from "./x"',
        "pkg/x.ts": "export class A {}",
    }

    def read(path: str) -> FileSyntax:
        reader = read_python if path.endswith(".py") else read_typescript

        return reader(path, files[path])

    resolver = Resolver(files, read)

    python = resolver.resolve(read_python("m.py", "from pkg import A"))
    typescript = resolver.resolve(
        read_typescript("m.ts", 'import { A } from "./pkg"'),
    )

    assert [edge.target for edge in python.edges] == [
        "pkg/__init__.py",
        "pkg/x.py",
    ]
    assert [edge.target for edge in typescript.edges] == [
        "pkg/index.ts",
        "pkg/x.ts",
    ]


# Aliases


def test_an_alias_leads_to_a_file() -> None:
    project = Project(
        ["src/lib/x.tsx", "src/ui/index.ts", "src/old/y.ts"],
        options={
            "paths": {"@/*": ["./src/*", "./src/old/*"], "ui": ["./src/ui"]},
        },
    )

    assert project.targets(
        "deep/a.ts",
        'import "@/lib/x.js"\nimport "ui"\nimport "@/y"\nimport "@/ui/"',
    ) == ["src/lib/x.tsx", "src/ui/index.ts", "src/old/y.ts", "src/ui/index.ts"]


def test_an_alias_without_a_file_is_listed() -> None:
    project = Project(
        [],
        options={"paths": {"@/*": ["./src/*"], "*": ["./types/*"]}},
    )

    assert project.resolve(
        "a.ts",
        'import "@/gone"\nimport "react"',
    ) == missing("@/gone")


def test_base_url_gives_files_or_packages() -> None:
    project = Project(["src/lib/x.ts"], options={"baseUrl": "src"})

    assert project.targets(
        "a.ts",
        'import "lib/x"\nimport "lib/gone"\nimport "react"',
    ) == ["src/lib/x.ts"]


# Names that are passed on


UI = {
    "ui/index.ts": """
        export { Button, type Props as ButtonProps } from "./Button"
        export { default as Card } from "./Card"
        export { default } from "./Card"
        export * from "./form"
        export * as icons from "./icons"
        export const here = 1
        """,
    "ui/Button.tsx": "export function Button() {}\nexport type Props = {}",
    "ui/Card.tsx": "export default function Card() {}",
    "ui/form.ts": "export const Form = 1\nconst hidden = 1\nexport default 1",
    "ui/icons.ts": "export const Icon = 1",
}


@pytest.mark.parametrize(
    ("names", "further"),
    [
        ("{ Button }", ["ui/Button.tsx"]),
        ("{ ButtonProps as P }", ["ui/Button.tsx"]),
        ("{ Card }", ["ui/Card.tsx"]),
        ("Any", ["ui/Card.tsx"]),
        ("{ Form }", ["ui/form.ts"]),
        ("{ icons }", ["ui/icons.ts"]),
        ("{ here }", []),
        ("{ hidden }", []),
        ("{ unknown }", []),
        ("* as ui", []),
    ],
)
def test_a_name_passed_on_gives_both_edges(
    names: str,
    further: list[str],
) -> None:
    targets = Project(UI).targets("a.ts", f'import {names} from "./ui"')

    assert targets == [*further, "ui/index.ts"] or targets == [
        "ui/index.ts",
        *further,
    ]


def test_both_edges_have_the_imported_name() -> None:
    resolved = Project(UI).resolve("a.ts", 'import { Card as C } from "./ui"')

    assert resolved.edges == (
        ImportEdge("a.ts", "ui/Card.tsx", "Card", 1, 1),
        ImportEdge("a.ts", "ui/index.ts", "Card", 1, 1),
    )


def test_default_is_never_passed_on_by_a_star() -> None:
    project = Project({"i.ts": 'export * from "./x"', "x.ts": "export default 1"})

    assert project.targets("a.ts", 'import x from "./i"') == ["i.ts"]


def test_a_star_is_followed_only_to_a_file_that_has_the_name() -> None:
    project = Project(
        {
            "index.ts": 'export * from "react"\nexport * from "./a"\n'
            'export * from "./b"\nexport * from "./data.json"',
            "a.ts": "const X = 1",
            "b.ts": 'export * from "./deep"',
            "deep.ts": "export const X = 1",
            "data.json": "{}",
        },
    )

    assert project.targets("m.ts", 'import { X } from "."') == [
        "deep.ts",
        "index.ts",
    ]


def test_a_star_to_a_package_is_silent() -> None:
    project = Project(
        {"index.ts": 'export * from "react"\nexport * from "./a"', "a.ts": ""},
    )

    assert project.targets("m.ts", 'import { Y } from "."') == ["index.ts"]


@pytest.mark.parametrize(
    "star",
    ["./gone", "./unreadable", "./data.json", "./.env", "./deep", "../../up"],
)
def test_a_name_that_a_lost_star_may_have_is_listed(star: str) -> None:
    project = Project(
        {
            "ui/index.ts": f'export * from "{star}"\nexport * from "./here"',
            "ui/here.ts": "export const Here = 1\nexport { A } from './a'",
            "ui/a.ts": "",
            "ui/deep.ts": 'export * from "./gone"',
            "ui/unreadable.ts": "",
            "ui/data.json": "{}",
            "ui/.env.ts": "",
        },
        unreadable=["ui/unreadable.ts"],
    )

    resolved = project.resolve("m.ts", 'import {\n  Here,\n  X,\n} from "./ui"')

    assert [(edge.name, edge.target) for edge in resolved.edges] == [
        ("Here", "ui/here.ts"),
        ("Here", "ui/index.ts"),
        ("X", "ui/index.ts"),
    ]
    assert resolved.not_followed == (NotFollowed("m.ts", 3, '"./ui"'),)
    # These can't come from the lost file: one is found, the other is
    # never passed on by a star.
    assert project.targets("m.ts", 'import { A } from "./ui"') == [
        "ui/a.ts",
        "ui/index.ts",
    ]
    assert project.targets("m.ts", 'import D from "./ui"') == ["ui/index.ts"]


def test_a_lost_star_in_a_circle_is_listed() -> None:
    project = Project(
        {
            "one.ts": 'export * from "./two"\nexport * from "./gone"',
            "two.ts": 'export * from "./one"',
        },
    )

    resolved = project.resolve("m.ts", 'import { A } from "./one"')

    assert [edge.target for edge in resolved.edges] == ["one.ts"]
    assert resolved.not_followed == (NotFollowed("m.ts", 1, '"./one"'),)


def test_an_explicit_name_beats_a_star() -> None:
    project = Project(
        {
            "index.ts": 'export * from "./a"\nexport { X } from "./b"',
            "a.ts": "export const X = 1",
            "b.ts": "export const X = 1",
        },
    )

    assert project.targets("m.ts", 'import { X } from "."') == [
        "b.ts",
        "index.ts",
    ]


def test_any_file_can_pass_a_name_on_with_export_from() -> None:
    project = Project(
        {
            "facade.ts": 'export { a as b } from "./x"',
            "x.ts": 'export { c as a } from "./y"',
            "y.ts": "export const c = 1",
        },
    )

    assert project.targets("m.ts", 'import { b } from "./facade"') == [
        "facade.ts",
        "y.ts",
    ]


def test_import_then_export_passes_on_only_in_an_index_file() -> None:
    source = """
        import Default, { A, b as c } from "./x"
        import * as all from "./x"
        export { A, c as d, all }
        export default Default
        """
    project = Project(
        {
            "lib/index.ts": source,
            "lib/third.ts": source,
            "lib/x.ts": "export const A = 1, b = 1\nexport default 1",
        },
    )

    for names in ("{ A }", "{ d }", "{ all }", "D"):
        assert project.targets("m.ts", f'import {names} from "./lib"') == [
            "lib/index.ts",
            "lib/x.ts",
        ]
        assert project.targets("m.ts", f'import {names} from "./lib/third"') == [
            "lib/third.ts",
        ]


def test_a_name_from_a_package_ends_where_it_is_passed_on() -> None:
    project = Project(
        {
            "index.ts": 'export { A } from "./ui"\nexport { C } from "react"',
            "ui.ts": 'export { A } from "react"',
        },
    )

    assert project.targets("m.ts", 'import { A } from "."') == ["index.ts", "ui.ts"]
    assert project.targets("m.ts", 'import { C } from "."') == ["index.ts"]


@pytest.mark.parametrize(
    "ui",
    [
        'export { B } from "./gone"',
        'export { X as B } from "@/gone"',
        'export * as B from "./gone"',
    ],
)
def test_a_name_from_a_missing_file_is_listed(ui: str) -> None:
    project = Project(
        {"index.ts": 'export { B } from "./ui"', "ui.ts": ui},
        options={"paths": {"@/*": ["./*"]}},
    )

    resolved = project.resolve("m.ts", 'import { B } from "."')

    assert [edge.target for edge in resolved.edges] == ["index.ts", "ui.ts"]
    assert resolved.not_followed == (NotFollowed("m.ts", 1, '"."'),)


def test_a_file_that_cannot_be_read_is_still_where_the_name_comes_from() -> None:
    project = Project(
        {
            "index.ts": 'export { A } from "./a"\n'
            'export { default as L } from "./L.vue"',
            "a.ts": "",
            "L.vue": "",
        },
        unreadable=["a.ts"],
    )

    assert project.targets("m.ts", 'import { A } from "."') == ["a.ts", "index.ts"]
    assert project.targets("m.ts", 'import { L } from "."') == ["L.vue", "index.ts"]


def test_passing_on_through_an_alias() -> None:
    project = Project(
        {
            "src/index.ts": 'export { A } from "@/x"',
            "src/x.ts": "export const A = 1",
        },
        options={"paths": {"@/*": ["./src/*"], "lib": ["./src"]}},
    )

    assert project.targets("m.ts", 'import { A } from "lib"') == [
        "src/index.ts",
        "src/x.ts",
    ]


@pytest.mark.parametrize(
    ("one", "two"),
    [
        ('export { A } from "./two"', 'export { A } from "./one"'),
        ('export * from "./two"', 'export * from "./one"'),
        ('export { A } from "./two"', 'export * from "./one"'),
        ('export { A } from "./one"', ""),
        (
            'export { A as B, B as A } from "./two"',
            'export { A as B, B as A } from "./one"',
        ),
    ],
)
def test_circular_exports_end_without_a_guess(one: str, two: str) -> None:
    project = Project({"one.ts": one, "two.ts": two})

    assert project.targets("m.ts", 'import { A } from "./one"') == ["one.ts"]


def test_a_very_long_chain_is_followed() -> None:
    files = {
        f"p{number}/index.ts": f'export * from "../p{number + 1}"'
        for number in range(2_000)
    }
    files["p2000/index.ts"] = "export const A = 1"

    assert Project(files).targets("m.ts", 'import { A } from "./p0"') == [
        "p0/index.ts",
        "p2000/index.ts",
    ]


def test_running_out_of_steps_is_said_and_gives_no_guess(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(typescript_paths, "_MAX_STEPS", 3)
    files = {
        f"p{number}.ts": f'export {{ A }} from "./p{number + 1}"'
        for number in range(4)
    }
    files["p4.ts"] = "export const A = 1"

    resolved = Project(files).resolve("m.ts", 'import { A } from "./p0"')

    assert [edge.target for edge in resolved.edges] == ["p0.ts"]
    assert resolved.not_followed == (NotFollowed("m.ts", 1, '"./p0"'),)


def test_files_are_read_once_and_only_for_a_name() -> None:
    project = Project(UI)

    project.targets("a.ts", 'import "./ui"\nimport * as ui from "./ui"')
    assert project.reads == []

    for name in ("Button", "Form", "unknown", "Card"):
        project.targets("a.ts", f'import {{ {name} }} from "./ui"')

    assert sorted(project.reads) == sorted(set(project.reads))


def test_a_file_with_a_secret_like_name_is_never_read() -> None:
    project = Project([".env.ts"])

    assert project.targets("a.ts", 'import { KEY } from "./.env"') == [".env.ts"]
    assert project.reads == []


# This repository


def test_every_import_of_this_repositorys_frontend_is_followed() -> None:
    frontend = REPOSITORY / "frontend"
    paths = [
        path.relative_to(REPOSITORY).as_posix()
        for path in (
            *frontend.glob("*.*"),
            *(frontend / "src").rglob("*"),
            *(frontend / "rendered").rglob("*"),
        )
        if path.is_file()
    ]

    def text(path: str) -> str:
        return (REPOSITORY / path).read_text(encoding="utf-8")

    def read(path: str) -> FileSyntax:
        return read_typescript(path, text(path))

    resolver = Resolver(paths, read, load_aliases(paths, text))
    found = [resolver.resolve(read(path)) for path in paths if path.endswith(CODE)]

    assert [miss for item in found for miss in item.not_followed] == []
    assert sum(len(item.edges) for item in found) > 300


@pytest.mark.parametrize(
    "index",
    [
        """
        import { A } from "./a"
        import { B } from "./b"
        export { A as W }
        export { B as W }
        """,
        """
        import A from "./a"
        import { B } from "./b"
        export default A
        export { B as default }
        """,
    ],
)
def test_an_index_that_exports_a_name_twice_does_not_stop_the_reading(index: str) -> None:
    """Not valid, but a bad merge leaves it."""

    project = Project(
        {
            "ui/index.ts": index,
            "ui/a.ts": "export const A = 1\nexport default A",
            "ui/b.ts": "export const B = 1",
        }
    )

    targets = project.targets("x.ts", 'import D, { W } from "./ui"')

    assert "ui/index.ts" in targets
