"""Tests for finding what a change may have broken."""

import subprocess
import sys
import time
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import pytest

from app.graph.impact import (
    ChangedFile,
    Impact,
    ImpactItem,
    ImpactPlace,
    find_impact,
)
from app.graph.resolver import NotFollowed
from app.graph.snapshot import Readings

BACKEND = Path(__file__).parents[2]

Files = Mapping[str, str | None]


def impact_of(
    before: Mapping[str, str],
    change: Files,
    *,
    moved: Mapping[str, str] | None = None,
    unstaged: Mapping[str, set[int]] | None = None,
    **options: Any,
) -> Impact:
    """The impact of a change, given as path -> new text or None.

    Lines that are not in the old text count as added. ``moved`` maps a
    new path to its old one.
    """

    moved = moved or {}
    index = {
        path: text
        for path, text in {**before, **change}.items()
        if text is not None and path not in moved.values()
    }
    changed = []

    for path in change:
        old_path = moved.get(path, path if path in before else None)
        old = before.get(old_path or "", "").split("\n")
        lines = index.get(path, "").split("\n")
        changed.append(
            ChangedFile(
                old_path,
                path if path in index else None,
                frozenset(
                    number
                    for number, line in enumerate(lines, 1)
                    if line not in old
                ),
            ),
        )

    head = {
        item.old_path: before[item.old_path]
        for item in changed
        if item.old_path
    }

    return find_impact(
        head,
        index,
        changed,
        unstaged or {},
        Readings(),
        **options,
    )


def shown(items: tuple[ImpactItem, ...]) -> list[tuple[str, str, list[str]]]:
    return [
        (
            item.name,
            item.what,
            [f"{place.path}:{place.line}" for place in item.places],
        )
        for item in items
    ]


SERVICE = "class Service:\n    def __init__(self, store): ...\n"
CALLER = "from app.service import Service\n\ndef go(store):\n    Service({})\n"
CALLERS = {
    "app/service.py": SERVICE,
    "app/a.py": CALLER.format("store"),
    "app/b.py": CALLER.format("store"),
    "tests/test_c.py": CALLER.format("store"),
}
NEW_SERVICE = SERVICE.replace("store", "store, checker")


def test_a_constructor_that_requires_more() -> None:
    impact = impact_of(
        CALLERS,
        {
            "app/service.py": NEW_SERVICE,
            "app/a.py": CALLER.format("store, None"),
        },
    )

    assert impact.items == (
        ImpactItem(
            path="app/service.py",
            name="Service(...)",
            what='now requires "checker"',
            places=(
                ImpactPlace("app/b.py", 4, "go", None),
                ImpactPlace("tests/test_c.py", 4, "go", None),
            ),
            more=0,
            already_updated=1,
            through=None,
        ),
    )
    assert impact.tests == ("tests/test_c.py",)
    # ``go`` in a.py is changed too, but nothing uses it.
    assert shown(impact.others) == [("go", "changed inside", [])]
    assert impact.other_places == 0


def test_an_optional_parameter_is_only_counted() -> None:
    impact = impact_of(
        CALLERS,
        {"app/service.py": SERVICE.replace("store", "store, checker=None")},
    )

    assert impact.items == ()
    assert [item.name for item in impact.others] == ["Service(...)"]
    assert impact.other_places == 3


def test_a_call_over_several_lines_is_updated_by_any_of_them() -> None:
    call = "from app.f import f\n\nf(\n    1,\n{})\n"
    before = {"app/f.py": "def f(a): ...\n", "app/a.py": call.format("")}
    impact = impact_of(
        before,
        {
            "app/f.py": "def f(a, b): ...\n",
            "app/a.py": call.format("    2,\n"),
        },
    )

    assert impact.items == ()


def test_a_caller_fixed_but_not_staged_has_a_note() -> None:
    impact = impact_of(
        CALLERS,
        {"app/service.py": NEW_SERVICE},
        unstaged={"app/a.py": {4}, "app/b.py": {1}},
    )

    assert [
        (place.path, place.note) for place in impact.items[0].places
    ] == [
        ("app/a.py", "fixed in your working copy, not staged"),
        ("app/b.py", None),
        ("tests/test_c.py", None),
    ]


TOKENS = "def count(text): ...\n\ndef cut(text): ...\n"
USER = "import os\nfrom app.tokens import count\n\ncount(1)\ncount(2)\n"


def test_a_removed_function_that_is_still_imported() -> None:
    impact = impact_of(
        {"app/tokens.py": TOKENS, "app/user.py": USER},
        {"app/tokens.py": "def cut(text): ...\n"},
    )

    assert impact.items == (
        ImpactItem(
            path="app/tokens.py",
            name="count",
            what="was removed",
            places=(
                ImpactPlace(
                    "app/user.py",
                    2,
                    "",
                    None,
                    is_import=True,
                    more_uses=2,
                ),
            ),
            more=0,
            already_updated=0,
            through=None,
        ),
    )
    assert impact.others == ()


def test_a_removed_name_used_through_its_module() -> None:
    impact = impact_of(
        {
            "app/tokens.py": TOKENS,
            "app/user.py": "from app import tokens\n\ntokens.count(1)\n",
        },
        {"app/tokens.py": "def cut(text): ...\n"},
    )

    [place] = impact.items[0].places

    assert (place.line, place.is_import, place.more_uses) == (3, False, 0)


def test_a_removed_name_passed_on_by_a_package() -> None:
    impact = impact_of(
        {
            "app/tokens/__init__.py": "from app.tokens.all import count\n",
            "app/tokens/all.py": TOKENS,
            "app/user.py": USER,
        },
        {"app/tokens/all.py": "def cut(text): ...\n"},
    )

    assert shown(impact.items) == [
        ("count", "was removed", ["app/tokens/__init__.py:1", "app/user.py:2"]),
    ]


@pytest.mark.parametrize(
    "new",
    [
        "from app.other import count\n\ndef cut(text): ...\n",
        "from app.other import *\n\ndef cut(text): ...\n",
        # Not valid Python: nothing is known about it.
        "def count(\n",
    ],
)
def test_a_name_that_may_still_be_there_was_not_removed(new: str) -> None:
    impact = impact_of(
        {
            "app/tokens.py": TOKENS,
            "app/user.py": USER,
            "app/other.py": "",
        },
        {"app/tokens.py": new, "app/other.py": "def count(text): ...\n"},
    )

    assert impact.items == ()


def test_the_same_name_from_elsewhere_is_no_use() -> None:
    impact = impact_of(
        {
            "app/tokens.py": TOKENS,
            "app/other.py": "def count(): ...\n",
            "app/a.py": "from app.other import count\ncount()\n",
            "app/b.py": "def count(): ...\ncount()\n",
        },
        {"app/tokens.py": "def cut(text): ...\n"},
    )

    assert impact.items == ()


def test_two_files_that_lose_names_the_other_uses() -> None:
    """Each is asked about as it is now, not as it was."""

    impact = impact_of(
        {
            "app/a.py": "from app.b import two\n\ndef one(): two()\n",
            "app/b.py": "def two(): ...\n\ndef old(): ...\n",
        },
        {
            "app/a.py": "\n\n\nfrom app.b import two\n",
            "app/b.py": "from app.a import one\n",
        },
    )

    # The import of ``one`` is a new line, so it counts as updated.
    assert shown(impact.items) == [("two", "was removed", ["app/a.py:4"])]


def moved(user: str, **files: str) -> Impact:
    return impact_of(
        {"app/tokens.py": TOKENS, "app/user.py": USER, **files},
        {"app/text/tokens.py": TOKENS, "app/user.py": user},
        moved={"app/text/tokens.py": "app/tokens.py"},
    )


def test_a_moved_file_with_importers_that_were_updated() -> None:
    impact = moved(USER.replace("app.tokens", "app.text.tokens"))

    assert impact.items == ()
    assert impact.others == ()
    assert impact.not_followed == ()


def test_a_moved_file_with_importers_that_were_not() -> None:
    impact = moved(USER)

    assert [(item.path, item.name) for item in impact.items] == [
        ("app/tokens.py", "count"),
    ]
    assert impact.items[0].places == (
        ImpactPlace(
            "app/user.py",
            2,
            "",
            None,
            is_import=True,
            more_uses=2,
        ),
    )
    # It is in the list already.
    assert impact.not_followed == ()


def test_a_deleted_file_that_is_imported_as_a_whole() -> None:
    impact = impact_of(
        {
            "app/tokens.py": TOKENS,
            "app/shim.py": "from app.tokens import count\n",
            "app/a.py": "import app.tokens\n",
            "app/b.py": "from app import tokens\n\ntokens.count(1)\n",
            "app/c.py": "from app.shim import count\n",
        },
        {"app/tokens.py": None, "app/shim.py": None},
    )

    assert shown(impact.items) == [
        ("shim.py", "was removed", ["app/c.py:1"]),
        # What c.py imports from the shim is gone as well.
        ("count", "was removed", ["app/b.py:1", "app/c.py:1"]),
        ("tokens.py", "was removed", ["app/a.py:1"]),
    ]


def test_a_file_that_became_a_package_is_still_there() -> None:
    before = {"app/tokens.py": TOKENS, "app/user.py": USER}
    same = impact_of(before, {
        "app/tokens.py": None,
        "app/tokens/__init__.py": TOKENS,
    })
    less = impact_of(before, {
        "app/tokens.py": None,
        "app/tokens/__init__.py": "def cut(text): ...\n",
    })

    assert same.items == ()
    assert shown(less.items) == [("count", "was removed", ["app/user.py:2"])]


def test_a_project_that_moved_into_a_folder_breaks_no_import() -> None:
    user = "from app.tokens import count\n"
    impact = impact_of(
        {
            "app/__init__.py": "",
            "app/tokens.py": TOKENS,
            "app/user.py": user,
        },
        {
            "src/app/__init__.py": "",
            "src/app/tokens.py": TOKENS,
            "src/app/user.py": user,
        },
        moved={
            "src/app/__init__.py": "app/__init__.py",
            "src/app/tokens.py": "app/tokens.py",
            "src/app/user.py": "app/user.py",
        },
    )

    assert impact.items == ()


STORE = """
class Store:
    def find(self, text): ...

class Fast(Store):
    def find(self, text): ...

class Slow(Store):
    def find(self, text{}): ...

def ask(store: Store, fast: Fast, slow: Slow):
    store.find(1)
    fast.find(1)
    slow.find(1)
"""


def test_a_changed_interface_and_the_methods_that_did_not_follow() -> None:
    before = STORE.format("")
    new = before.replace("text", "text, limit", 1).replace(
        "class Slow(Store):\n    def find(self, text",
        "class Slow(Store):\n    def find(self, text, limit",
    )
    impact = impact_of({"app/store.py": before}, {"app/store.py": new})

    assert [
        (item.name, item.through, [place.line for place in item.places])
        for item in impact.items
    ] == [
        ("Fast.find", "Store", [6, 13]),
        ("Slow.find", None, [14]),
        ("Store.find", None, [12]),
    ]
    assert {item.what for item in impact.items} == {'now requires "limit"'}


def test_a_changed_override_and_the_calls_through_its_base() -> None:
    before = STORE.format("")
    new = STORE.format(", limit")
    impact = impact_of({"app/store.py": before}, {"app/store.py": new})

    assert [
        (item.name, item.through, [place.line for place in item.places])
        for item in impact.items
    ] == [
        ("Slow.find", None, [14]),
        ("Store.find", "Slow", [3, 12]),
    ]


def test_an_interface_that_catches_up_with_its_methods() -> None:
    before = STORE.replace("text): ...", "text, limit=1): ...").format(
        ", limit=1",
    )
    before = before.replace("text, limit=1", "text", 1)
    new = before.replace("text", "text, limit", 1)
    impact = impact_of({"app/store.py": before}, {"app/store.py": new})

    assert shown(impact.items) == [
        ("Store.find", 'now requires "limit"', ["app/store.py:12"]),
    ]


def test_a_removed_method_that_a_base_still_has() -> None:
    before = {
        "app/a.py": (
            "from pydantic import BaseModel\n\n"
            "class Base:\n    def run(self): ...\n\n"
            "class One(Base):\n    def run(self): ...\n    def go(self): ...\n\n"
            "class Two(BaseModel):\n    def json(self): ...\n"
        ),
        "app/b.py": (
            "from app.a import One, Two\n\n"
            "One().run()\nOne().go()\nTwo().json()\n"
        ),
    }
    new = (
        before["app/a.py"]
        .replace("One(Base):\n    def run(self): ...", "One(Base):")
        .replace("def go(self): ...", "...")
        .replace("def json(self): ...", "...")
    )
    impact = impact_of(before, {"app/a.py": new})

    # Pydantic may have ``json``: that is not known.
    assert shown(impact.items) == [("One.go", "was removed", ["app/b.py:4"])]


def test_a_changed_body_is_only_counted() -> None:
    impact = impact_of(
        {
            "app/tokens.py": "def count(text):\n    return 1\n\nLIMIT = 1\n",
            "app/user.py": USER,
        },
        {"app/tokens.py": "def count(text):\n    return 2\n\nLIMIT = 1\n"},
    )

    assert impact.items == ()
    assert shown(impact.others) == [
        ("count", "changed inside", ["app/user.py:4", "app/user.py:5"]),
    ]
    assert impact.other_places == 2


def test_a_changed_method_does_not_change_its_class() -> None:
    before = "class A:\n    def run(self):\n        return 1\n    x = 1\n"

    def others(new: str) -> list[str]:
        impact = impact_of({"app/a.py": before}, {"app/a.py": new})

        return [item.name for item in impact.others]

    assert others(before.replace("return 1", "return 2")) == ["A.run"]
    assert others(before.replace("x = 1", "x = 2")) == ["A"]
    assert others("\n\n" + before) == []


def test_other_line_ends_are_no_change() -> None:
    before = "def run():\n    return 1\n\nx = 1\n"

    for end in ("\r\n", "\r"):
        impact = impact_of(
            {"app/a.py": before},
            {"app/a.py": before.replace("\n", end)},
        )

        assert impact.others == ()


def test_changed_tests_are_not_counted() -> None:
    impact = impact_of(
        {"tests/test_a.py": "def test_a():\n    assert 1\n"},
        {"tests/test_a.py": "def test_a():\n    assert 2\n"},
    )

    assert (impact.items, impact.others) == ((), ())


def test_a_fixture_that_asks_for_another() -> None:
    """Pytest gives it, so the tests need no change."""

    conftest = (
        "import pytest\n\n@pytest.fixture\ndef a(): ...\n\n"
        "@pytest.fixture\ndef b({}): ...\n"
    )
    impact = impact_of(
        {
            "tests/conftest.py": conftest.format(""),
            "tests/test_a.py": "def test_a(b): ...\n",
        },
        {"tests/conftest.py": conftest.format("a")},
    )

    assert impact.items == ()
    assert shown(impact.others) == [
        ("b", "changed inside", ["tests/test_a.py:1"]),
    ]


def test_a_route_names_its_decorator() -> None:
    route = '@router.post("/x")\ndef save({}): ...\n'
    user = "from app.api import save\nsave(1)\n"
    impact = impact_of(
        {"app/api.py": route.format("a"), "app/user.py": user},
        {"app/api.py": route.format("a, b")},
    )

    assert impact.items[0].called_by == "@router.post"


def test_a_class_named_as_a_base() -> None:
    base = "class Base:\n    def __init__(self, a{}): ...\n"
    users = (
        "from app.base import Base\n\n"
        "class One(Base): ...\n\n"
        "class Two(Base):\n"
        "    def __init__(self):\n"
        "        super().__init__(1)\n"
    )
    impact = impact_of(
        {"app/base.py": base.format(""), "app/users.py": users},
        {"app/base.py": base.format(", b")},
    )

    # ``Two`` passes the arguments on line 7, not on line 5.
    assert shown(impact.items) == [
        ("Base(...)", 'now requires "b"', ["app/users.py:3", "app/users.py:7"]),
    ]


@pytest.mark.parametrize(
    ("old", "new", "what"),
    [
        ("class A: ...", "class A:\n    def __init__(self, a): ...", "a"),
        ("class A(X): ...", "class A(X):\n    def __init__(self, a): ...", None),
        (
            "@dataclass\nclass A:\n    a: int",
            "class A:\n    def __init__(self, a): ...",
            None,
        ),
    ],
)
def test_a_constructor_that_was_not_there(
    old: str,
    new: str,
    what: str | None,
) -> None:
    top = "from dataclasses import dataclass\nfrom x import X\n"
    impact = impact_of(
        {"app/a.py": top + old, "app/b.py": "from app.a import A\nA()\n"},
        {"app/a.py": top + new},
    )

    assert [item.what for item in impact.items] == (
        [f'now requires "{what}"'] if what else []
    )


def test_removed_first_and_tests_last_with_a_limit() -> None:
    calls = "from app.f import f, g\n" + "f(1)\n" * 10
    before = {
        "app/f.py": "def f(a): ...\n\ndef g(): ...\n\ndef h(a): ...\n",
        "app/z.py": calls,
        "tests/test_a.py": "from app.f import f, h\nf(1)\nh(1)\n",
    }
    change = {"app/f.py": "def f(a, b): ...\n\ndef h(a, b): ...\n"}
    impact = impact_of(before, change)

    assert [(item.name, len(item.places), item.more) for item in impact.items] == [
        ("g", 1, 0),
        ("f", 8, 3),
        ("h", 1, 0),
    ]

    everything = impact_of(before, change, places_per_item=None)

    assert (len(everything.items[1].places), everything.items[1].more) == (11, 0)
    assert everything.items[1].places[-1].path == "tests/test_a.py"


def test_a_repository_without_a_commit() -> None:
    impact = impact_of({}, {"app/a.py": TOKENS, "app/user.py": USER})

    assert (impact.items, impact.others, impact.tests) == ((), (), ())


def test_what_was_not_looked_at_is_named() -> None:
    before = {
        "app/bad.py": "def (:\n",
        "app/a.py": "from app.gone import x\n",
        "app/large.py": "def f(): ...\n",
    }
    head = {path: before[path] for path in ("app/bad.py", "app/large.py")}
    impact = find_impact(
        head,
        {"app/bad.py": "x = 1\n", "app/a.py": before["app/a.py"]},
        [
            ChangedFile("app/bad.py", "app/bad.py", frozenset({1})),
            # Tracked, but its text was not given.
            ChangedFile("app/large.py", "app/large.py", frozenset()),
            ChangedFile("app/old.py", "app/a.py", frozenset()),
            ChangedFile("logo.png", "logo.png", frozenset()),
        ],
        {},
        Readings(),
        not_read=["app/huge.py"],
    )

    assert impact.not_read == ("app/huge.py", "app/large.py", "app/old.py")
    assert impact.not_followed == (
        NotFollowed("app/a.py", 1, "from app.gone import x"),
        NotFollowed(
            "app/bad.py",
            1,
            "the version before this change: syntax this Python cannot read",
        ),
    )
    assert impact.items == ()


def test_past_the_deadline_it_says_how_much_is_missing() -> None:
    impact = impact_of(
        CALLERS,
        {"app/service.py": NEW_SERVICE},
        deadline=time.monotonic() - 1,
    )

    assert impact.missing == len(CALLERS)
    assert impact.items == ()


TS = "export function run(a: string) {}\nexport const LIMIT = 1;\n"


def test_a_removed_typescript_name_that_is_still_imported() -> None:
    impact = impact_of(
        {
            "src/a.ts": TS,
            "src/index.ts": 'export { run } from "./a";\n',
            "src/b.tsx": 'import { run, LIMIT } from "./a";\n',
            "src/c.ts": 'import { run } from "./other";\n',
            "src/other.ts": "export function run() {}\n",
        },
        # Still there, but only for the file itself.
        {"src/a.ts": TS.replace("export function", "function")},
    )

    assert shown(impact.items) == [
        ("run", "was removed", ["src/b.tsx:1", "src/index.ts:1"]),
    ]
    assert all(place.is_import for place in impact.items[0].places)


def test_a_moved_typescript_file() -> None:
    before = {
        "src/a.ts": TS,
        "src/App.tsx": "export default function App() {}\n",
        "src/b.ts": 'import App from "./App";\nimport { run } from "./a";\n',
        "src/c.ts": 'import "./a";\n',
    }
    impact = impact_of(
        before,
        {"src/lib/a.ts": TS, "src/lib/App.tsx": before["src/App.tsx"]},
        moved={"src/lib/a.ts": "src/a.ts", "src/lib/App.tsx": "src/App.tsx"},
    )

    assert shown(impact.items) == [
        ("App", "was removed", ["src/b.ts:1"]),
        ("a.ts", "was removed", ["src/c.ts:1"]),
        ("run", "was removed", ["src/b.ts:2"]),
    ]


@pytest.mark.parametrize("path", ["src/a.tsx", "src/a/index.ts"])
def test_a_typescript_file_that_another_took_the_place_of(path: str) -> None:
    impact = impact_of(
        {"src/a.ts": TS, "src/b.ts": 'import { run } from "./a";\n'},
        {path: TS},
        moved={path: "src/a.ts"},
    )

    assert impact.items == ()


def test_the_graph_stays_light() -> None:
    code = (
        "import sys, app.graph.impact\n"
        "heavy = {'pydantic', 'pathspec', 'tree_sitter'}\n"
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
