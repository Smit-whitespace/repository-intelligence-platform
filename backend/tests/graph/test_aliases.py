"""Tests for the import names a tsconfig.json or jsconfig.json gives."""

import json
from collections.abc import Iterable, Mapping
from pathlib import Path

import pytest

from app.graph.aliases import Aliases, load_aliases

FRONTEND = Path(__file__).parents[3] / "frontend"


class Reads:
    """Made-up files, and which of them were read."""

    def __init__(
        self,
        files: Mapping[str, object],
        unreadable: Iterable[str] = (),
    ) -> None:
        self.files = {
            path: content if isinstance(content, str) else json.dumps(content)
            for path, content in files.items()
        }
        self.unreadable = set(unreadable)
        self.paths: list[str] = []

    def __call__(self, path: str) -> str | None:
        self.paths.append(path)

        return None if path in self.unreadable else self.files[path]


def load(files: Mapping[str, object]) -> Aliases:
    return load_aliases(files, Reads(files))


def config(
    paths: object = None,
    base: object = None,
    **more: object,
) -> dict[str, object]:
    options = {
        key: value
        for key, value in (("paths", paths), ("baseUrl", base))
        if value is not None
    }

    return {"compilerOptions": options, **more}


def problems(aliases: Aliases) -> list[tuple[str, int, str]]:
    return [(item.path, item.line, item.what) for item in aliases.problems]


SRC = {"@/*": ["./src/*"]}


# Which configuration counts


def test_this_repositorys_real_configuration() -> None:
    files = {
        f"frontend/{path.name}": path.read_text(encoding="utf-8")
        for path in FRONTEND.glob("tsconfig*.json")
    }
    assert len(files) == 3

    aliases = load(files)

    assert aliases.problems == ()
    assert aliases.expand("frontend/src/a.tsx", "@/lib/x") == [
        "frontend/src/lib/x",
    ]
    assert aliases.is_alias("frontend/src/a.tsx", "@/lib/x")
    assert not aliases.is_alias("frontend/src/a.tsx", "react")
    assert aliases.expand("backend/a.ts", "@/lib/x") == []


def test_nearest_folder_wins_and_is_not_joined_with_those_above() -> None:
    aliases = load(
        {
            "tsconfig.json": config({"@/*": ["./top/*"], "#/*": ["./x/*"]}),
            "web/jsconfig.json": config(SRC),
        },
    )

    assert aliases.expand("web/deep/down/a.ts", "@/b") == ["web/src/b"]
    assert aliases.expand("web/a.ts", "#/b") == []
    assert aliases.expand("other/a.ts", "@/b") == ["top/b"]


def test_tsconfig_comes_before_jsconfig_beside_it() -> None:
    aliases = load(
        {
            "tsconfig.json": config({"@/*": ["./ts/*"]}),
            "jsconfig.json": config({"@/*": ["./js/*"]}),
        },
    )

    assert aliases.expand("a.ts", "@/b") == ["ts/b"]


def test_other_configuration_names_are_only_used_when_referred_to() -> None:
    reads = Reads({"tsconfig.build.json": config(SRC)})

    assert load_aliases(reads.files, reads).expand("a.ts", "@/b") == []
    assert reads.paths == []


def test_a_relative_import_is_never_an_alias() -> None:
    aliases = load({"tsconfig.json": config({"*": ["./x/*"], ".*": ["./y"]}, ".")})

    for module in ("./a", "../a", ".", "..", ".\\a"):
        assert aliases.expand("src/m.ts", module) == []
        assert not aliases.is_alias("src/m.ts", module)


# paths and baseUrl


def test_paths_are_relative_to_base_url() -> None:
    aliases = load({"web/tsconfig.json": config({"@/*": ["lib/*"]}, "./src")})

    assert aliases.expand("web/a.ts", "@/b") == ["web/src/lib/b"]


def test_longest_prefix_wins_and_its_places_keep_their_order() -> None:
    aliases = load(
        {
            "tsconfig.json": config(
                {
                    "*": ["./any/*"],
                    "@/*": ["./src/*"],
                    "@/ui/*": ["./ui/*", "./old-ui/*"],
                    "@/ui/exact": ["./exact.ts"],
                },
            ),
        },
    )

    assert aliases.expand("a.ts", "@/ui/b") == ["ui/b", "old-ui/b"]
    assert aliases.expand("a.ts", "@/ui/exact") == ["exact.ts"]
    assert aliases.expand("a.ts", "@/uix") == ["src/uix"]
    assert aliases.expand("a.ts", "react") == ["any/react"]


def test_pattern_with_text_after_the_star() -> None:
    aliases = load({"tsconfig.json": config({"~*-page": ["./pages/*/main"]})})

    assert aliases.expand("a.ts", "~home-page") == ["pages/home/main"]
    assert aliases.expand("a.ts", "~home") == []
    assert aliases.expand("a.ts", "~page") == []


def test_base_url_alone_gives_bare_names_that_are_no_aliases() -> None:
    aliases = load({"tsconfig.json": config(base="src")})

    assert aliases.expand("a.ts", "lib/x") == ["src/lib/x"]
    assert not aliases.is_alias("a.ts", "lib/x")


def test_the_catch_all_is_no_alias() -> None:
    aliases = load({"tsconfig.json": config({"*": ["./types/*"], **SRC})})

    assert aliases.expand("a.ts", "react") == ["types/react"]
    assert not aliases.is_alias("a.ts", "react")
    assert aliases.is_alias("a.ts", "@/gone")


def test_config_dir_stands_for_the_folder_of_the_nearest_file() -> None:
    aliases = load(
        {
            "base.json": config({"@/*": ["${configDir}/src/*"]}),
            "a/tsconfig.json": {"extends": "../base.json"},
            "b/tsconfig.json": {"extends": "../base"},
        },
    )

    assert aliases.expand("a/m.ts", "@/x") == ["a/src/x"]
    assert aliases.expand("b/m.ts", "@/x") == ["b/src/x"]


# extends


def test_extended_paths_stay_relative_to_the_file_that_declares_them() -> None:
    aliases = load(
        {
            "config/base.json": config({"@/*": ["../shared/*"]}),
            "web/tsconfig.json": {"extends": "../config/base"},
        },
    )

    assert aliases.expand("web/a.ts", "@/x") == ["shared/x"]


def test_own_settings_replace_extended_ones_one_by_one() -> None:
    aliases = load(
        {
            "base.json": config({"@/*": ["lib/*"], "#/*": ["x/*"]}, "./base"),
            "own-paths/tsconfig.json": {
                **config({"@/*": ["mine/*"]}),
                "extends": "../base.json",
            },
            "own-base/tsconfig.json": {
                **config(base="."),
                "extends": "../base.json",
            },
            "none/tsconfig.json": {
                "compilerOptions": {"paths": None, "baseUrl": None},
                "extends": "../base.json",
            },
        },
    )

    assert aliases.expand("own-paths/a.ts", "@/x") == ["base/mine/x"]
    assert aliases.expand("own-paths/a.ts", "#/x") == ["base/#/x"]
    assert aliases.expand("own-base/a.ts", "@/x") == ["own-base/lib/x"]
    assert aliases.expand("none/a.ts", "@/x") == []


def test_the_last_of_several_extended_files_wins() -> None:
    aliases = load(
        {
            "one.json": config({"@/*": ["./one/*"]}, "."),
            "two.json": {"extends": "./three.json"},
            "three.json": config({"@/*": ["./three/*"]}),
            "tsconfig.json": {"extends": ["./one.json", "./two.json"]},
        },
    )

    assert aliases.expand("a.ts", "@/x") == ["three/x"]
    assert aliases.expand("a.ts", "y") == ["y"]


@pytest.mark.parametrize(
    ("extends", "why"),
    [
        ("@tsconfig/node20/tsconfig.json", "is a package"),
        ("./gone", "is not in the repository"),
        ("../../up.json", "is not in the repository"),
        ("/etc/x.json", "is not in the repository"),
        ("C:/x.json", "is not in the repository"),
        (".\\base.json", "is not in the repository"),
    ],
)
def test_an_extended_file_that_cannot_be_followed_is_a_problem(
    extends: str,
    why: str,
) -> None:
    text = json.dumps({"extends": extends, **config(SRC)}, indent=2)

    aliases = load({"web/base.json": "{}", "web/tsconfig.json": text})

    assert problems(aliases) == [
        ("web/tsconfig.json", 2, f'extends "{extends}", which {why}'),
    ]
    # The rest of the file still counts.
    assert aliases.expand("web/a.ts", "@/x") == ["web/src/x"]


def test_circular_extends_and_references_end() -> None:
    aliases = load(
        {
            "tsconfig.json": {
                "extends": "./b.json",
                "references": [{"path": "."}, {"path": "./b.json"}],
            },
            "b.json": {
                **config(SRC),
                "extends": "./tsconfig.json",
                "references": [{"path": "./tsconfig.json"}],
            },
        },
    )

    assert aliases.expand("a.ts", "@/x") == ["src/x"]
    assert aliases.problems == ()


# references


def test_references_are_followed_to_files_and_folders() -> None:
    aliases = load(
        {
            "tsconfig.json": {
                "files": [],
                "references": [{"path": "./packages/a"}, {"path": "./b.json"}],
            },
            "packages/a/tsconfig.json": {
                "references": [{"path": "../c/tsconfig.json"}],
            },
            "packages/c/tsconfig.json": config({"c/*": ["./*"]}),
            "b.json": config({"b/*": ["./b/*"]}),
        },
    )

    assert aliases.expand("a.ts", "b/x") == ["b/x"]
    assert aliases.expand("a.ts", "c/x") == ["packages/c/x"]


def test_references_of_an_extended_file_do_not_count() -> None:
    aliases = load(
        {
            "tsconfig.json": {"extends": "./base.json"},
            "base.json": {"references": [{"path": "./other.json"}]},
            "other.json": config(SRC),
        },
    )

    assert aliases.expand("a.ts", "@/x") == []


def test_the_reference_that_includes_the_file_comes_first() -> None:
    aliases = load(
        {
            "tsconfig.json": {
                "files": [],
                "references": [
                    {"path": "./tsconfig.node.json"},
                    {"path": "./tsconfig.web.json"},
                    {"path": "./tsconfig.test.json"},
                ],
            },
            "tsconfig.node.json": config(
                {"@/*": ["./main/*"], "node/*": ["./main/*"]},
                include=["main", "vite.config.ts"],
            ),
            "tsconfig.web.json": config(
                {"@/*": ["./web/*"]},
                include=["./web/**/*.ts", "web/**/*.tsx"],
                exclude=["**/*.test.ts", "web/old"],
            ),
            "tsconfig.test.json": config({"@/*": ["./tests/*"]}, files=["t.ts"]),
        },
    )

    assert aliases.expand("main/a/b.ts", "@/x") == ["main/x"]
    assert aliases.expand("vite.config.ts", "@/x") == ["main/x"]
    assert aliases.expand("web/deep/b.tsx", "@/x") == ["web/x"]
    assert aliases.expand("t.ts", "@/x") == ["tests/x"]
    # An alias that only another reference has is still followed.
    assert aliases.expand("web/b.ts", "node/x") == ["main/x"]
    # Included by none: the order of the references.
    assert aliases.expand("web/b.test.ts", "@/x") == ["main/x"]
    assert aliases.expand("web/old/b.ts", "@/x") == ["main/x"]


def test_bare_names_of_another_project_are_not_for_this_projects_files() -> None:
    aliases = load(
        {
            "a/tsconfig.json": {
                "include": ["src"],
                "references": [{"path": "../b"}, {"path": "../c"}],
            },
            "b/tsconfig.json": config({"*": ["./any/*"]}),
            "c/tsconfig.json": config(base="./src"),
        },
    )

    assert aliases.expand("a/src/m.ts", "events") == []


@pytest.mark.parametrize("path", ["./gone", "../..", ".\\b", 5, None])
def test_a_reference_that_leads_nowhere_is_a_problem(path: object) -> None:
    aliases = load(
        {"web/tsconfig.json": {**config(SRC), "references": [{"path": path}]}},
    )

    assert len(aliases.problems) == 1
    assert aliases.expand("web/a.ts", "@/x") == ["web/src/x"]


# Reading the text


def test_comments_and_trailing_commas() -> None:
    aliases = load(
        {
            "tsconfig.json": """\ufeff{
              // a "quoted" word, and /* no block
              "compilerOptions": { /* over
                 lines, "paths": {} */
                "paths": {
                  "http://x/*": ["./a//*", ], // the end
                  "/*b/": ["./b,]"],
                  "q\\"//*": ["./q/*"],
                },
              },
            }""",
        },
    )

    assert aliases.problems == ()
    assert aliases.expand("m.ts", "http://x/y") == ["a/y"]
    assert aliases.expand("m.ts", "/xb/") == ["b,]"]
    assert aliases.expand("m.ts", 'q"//y') == ["q/y"]


@pytest.mark.parametrize("text", ["", "  \n", "// nothing\n", "/* open", "{}"])
def test_an_empty_file_has_no_aliases_and_no_problem(text: str) -> None:
    aliases = load({"tsconfig.json": text})

    assert aliases.problems == ()
    assert aliases.expand("a.ts", "@/x") == []


@pytest.mark.parametrize(
    ("text", "line", "what"),
    [
        ('{\n  "a": 1\n  "b": 2\n}', 3, "not valid JSON"),
        ('{\n/* a\n b */ "a": }', 3, "not valid JSON"),
        ("[" * 200_000, 1, "too deeply nested to read"),
        ('{"a": ' + "9" * 5_000 + "}", 1, "not valid JSON"),
        ("/*" * 400_000, 1, "not valid JSON"),
        ('"' * 400_001, 1, "not valid JSON"),
        (", " * 400_000, 1, "not valid JSON"),
        (" " * 1_000_001, 1, "too large to read"),
        ("[]", 1, "not a JSON object"),
        ('"text"', 1, "not a JSON object"),
        ("null", 1, "not a JSON object"),
    ],
    ids=[
        "comma",
        "line after a comment",
        "deep",
        "number",
        "comments",
        "quotes",
        "commas",
        "huge",
        "list",
        "string",
        "null",
    ],
)
def test_text_that_is_no_configuration(
    text: str,
    line: int,
    what: str,
) -> None:
    aliases = load({"tsconfig.json": text})

    assert problems(aliases) == [("tsconfig.json", line, what)]
    assert aliases.expand("a.ts", "@/x") == []


@pytest.mark.parametrize(
    "content",
    [
        {"compilerOptions": []},
        {"compilerOptions": {"paths": []}},
        {"compilerOptions": {"paths": {"@/*": "./src/*"}}},
        {"compilerOptions": {"paths": {"@/*": [1]}}},
        {"compilerOptions": {"paths": {"@/*/*": ["./src/*"]}}},
        {"compilerOptions": {"paths": {"@/*": ["./*/*"]}}},
        {"compilerOptions": {"baseUrl": 3}},
        {"extends": 3},
        {"extends": [3]},
        {"references": {}},
        {"references": [3]},
    ],
)
def test_settings_of_the_wrong_kind_are_problems(content: object) -> None:
    aliases = load({"tsconfig.json": content})

    assert len(aliases.problems) == 1
    assert aliases.expand("a.ts", "@/x") == []


@pytest.mark.parametrize("key", ["files", "include", "exclude"])
@pytest.mark.parametrize("value", [3, {}, [3, None], ["\\", "/x", "../../y"]])
def test_file_lists_of_the_wrong_kind_do_no_harm(key: str, value: object) -> None:
    aliases = load({"tsconfig.json": {**config(SRC), key: value}})

    assert aliases.expand("a.ts", "@/x") == ["src/x"]


def test_an_unreadable_file_is_a_problem() -> None:
    reads = Reads({"tsconfig.json": "{}"}, unreadable=["tsconfig.json"])

    aliases = load_aliases(reads.files, reads)

    assert problems(aliases) == [("tsconfig.json", 1, "could not be read")]


def test_each_file_is_read_once_and_only_if_it_is_in_the_repository() -> None:
    reads = Reads(
        {
            "base.json": config(SRC),
            "tsconfig.json": {
                "extends": ["./base.json", "./gone.json"],
                "references": [{"path": "./a"}, {"path": "./b"}, {"path": "./gone"}],
            },
            "a/tsconfig.json": {"extends": "../base.json"},
            "b/tsconfig.json": {
                "extends": "../base.json",
                "references": [{"path": "../a"}],
            },
        },
    )

    aliases = load_aliases(reads.files, reads)
    aliases.expand("a/m.ts", "@/x")

    assert sorted(reads.paths) == sorted(reads.files)


def test_a_file_with_a_secret_like_name_is_never_read() -> None:
    reads = Reads(
        {
            "tsconfig.json": {
                "extends": "./credentials.json",
                "references": [{"path": "./.env.json"}],
            },
            "credentials.json": "{}",
            ".env.json": "{}",
        },
    )

    aliases = load_aliases(reads.files, reads)

    assert reads.paths == ["tsconfig.json"]
    assert [item.what for item in aliases.problems] == [
        'extends "./credentials.json", which may hold credentials',
        'references "./.env.json", which may hold credentials',
    ]


# Staying inside the repository


@pytest.mark.parametrize(
    "place",
    ["../../out/*", "/etc/*", "C:/x/*", "..\\..\\out\\*", ".\\src\\*"],
)
def test_places_outside_the_repository_are_problems(place: str) -> None:
    aliases = load({"web/tsconfig.json": config({"@/*": [place, "./src/*"]})})

    assert len(aliases.problems) == 1
    assert aliases.expand("web/a.ts", "@/x") == ["web/src/x"]


@pytest.mark.parametrize("base", ["../..", "/etc", "C:\\x", "..\\..", ".\\src"])
def test_a_base_url_outside_the_repository_is_a_problem(base: str) -> None:
    aliases = load({"web/tsconfig.json": config({"@/*": ["./src/*"]}, base)})

    assert len(aliases.problems) == 1
    assert aliases.expand("web/a.ts", "@/x") == []
    # Still an alias, so the import is listed as not followed.
    assert aliases.is_alias("web/a.ts", "@/x")
    assert aliases.expand("web/a.ts", "lib/x") == []


def test_an_import_cannot_climb_out_of_the_repository() -> None:
    aliases = load({"tsconfig.json": config(SRC, ".")})

    assert aliases.expand("a.ts", "@/../../etc/passwd") == []
    assert aliases.expand("a.ts", "lib/../../x") == []
    assert aliases.expand("a.ts", "@/a\\..\\..\\x") == []


def test_patterns_shared_by_many_projects_are_built_once() -> None:
    names = [f"@org/p{number}" for number in range(2_000)]
    files = {
        "base.json": config({name: [f"./{name}/src"] for name in names}),
        **{f"{name}/tsconfig.json": {"extends": "../../base.json"} for name in names},
    }

    # Two million patterns, if each project built its own.
    aliases = load(files)

    assert aliases.expand("@org/p7/a.ts", "@org/p1999") == ["@org/p1999/src"]
