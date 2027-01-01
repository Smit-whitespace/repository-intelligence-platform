"""Tests for finding what a change may have broken."""

import subprocess
import sys
import time
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import pytest

from app.graph import aliases
from app.graph.impact import (
    ChangedFile,
    Impact,
    ImpactItem,
    ImpactPlace,
    find_impact,
)
from app.graph.impact_project import Project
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


@pytest.mark.parametrize(
    ("old", "new", "items"),
    [
        (
            "id: str",
            "options: Options",
            [
                (
                    "run",
                    'now requires "options"',
                    ["app/b.py:2", "app/b.py:3"],
                ),
            ],
        ),
        (
            "id: str",
            "key: str",
            [("run", '"id" is now called "key"', ["app/b.py:3"])],
        ),
        (
            "id",
            "options: Options",
            [("run", '"id" is now called "options"', ["app/b.py:3"])],
        ),
        ("id: str", "id: Options", []),
        (
            "id: str = '', *args, **kw",
            "o: Options = None, *args, **kw",
            [
                (
                    "run",
                    'no longer takes "id"',
                    ["app/b.py:2", "app/b.py:3"],
                ),
            ],
        ),
        (
            "x='', **id: str",
            "x='', **o: Options",
            [("run", 'no longer takes "**id"', ["app/b.py:3"])],
        ),
    ],
)
def test_a_new_name_with_another_type(
    old: str,
    new: str,
    items: list[tuple[str, str, list[str]]],
) -> None:
    text = "from x import Options\ndef run({}): ...\n"
    impact = impact_of(
        {
            "app/a.py": text.format(old),
            "app/b.py": 'from app.a import run\nrun("s")\nrun(id="s")\n',
        },
        {"app/a.py": text.format(new)},
    )

    assert shown(impact.items) == items


def test_an_override_states_types_in_its_own_words() -> None:
    top = "class {}:\n    def run(self, {}): ...\n"
    impact = impact_of(
        {
            "app/a.py": top.format("Base", "id: str, /, a=0, b=0"),
            "app/b.py": "from app.a import Base\n\n"
            + top.format("Sub(Base)", "options: Options, /, a=0, b=0"),
            "app/c.py": "from app.a import Base\nfrom app.b import Sub\n\n"
            "def go(sub: Sub):\n"
            "    sub.run('s')\n    sub.run('s', 1)\n",
        },
        {"app/a.py": top.format("Base", "id: str, /, b=0, a=0")},
    )

    # The first call suits both, whatever the first parameter is called.
    assert shown(impact.items) == [
        (
            "Sub.run",
            "takes its arguments in a different order",
            ["app/b.py:4", "app/c.py:6"],
        ),
    ]


@pytest.mark.parametrize(
    ("base", "sub", "new_base", "new_sub", "lines"),
    [
        # Only the override states another type now.
        ("id: str", "id: str", None, "o: Options", [5, 6]),
        ("id: str, /", "id: str, /", None, "o: Options, /", [5, 6]),
        (
            "id: str = '', *r, **k",
            "id: str = '', *r, **k",
            None,
            "o: Options = 0, *r, **k",
            [5, 6],
        ),
        # Only the base does; the override has to follow.
        ("id: str", "id: str", "o: Options", None, [5, 6]),
        ("id: str, /", "id: str, /", "o: Options, /", None, [5, 6]),
        # A new name only, while the override has a type of its own.
        ("id: str", "id: Id", "key: str", None, []),
        ("id: str", "id: Id", None, "key: Id", []),
        ("id: str, /", "id: Id, /", "key: str, /", None, []),
        # Both changed in the same way.
        ("id: str", "id: str", "o: Options", "o: Options", [5, 6]),
        # The override follows its base at last: only calls of its own.
        (
            "id: str, a=0, b=0",
            "o: Options, b=0, a=0",
            None,
            "id: str, b=0, a=0",
            [6],
        ),
    ],
)
def test_another_type_in_a_method_or_its_override(
    base: str,
    sub: str,
    new_base: str | None,
    new_sub: str | None,
    lines: list[int],
) -> None:
    text = {
        "app/a.py": "class Base:\n    def run(self, {}): ...\n",
        "app/b.py": "from app.a import Base\n\n"
        "class Sub(Base):\n    def run(self, {}): ...\n",
    }
    impact = impact_of(
        {
            "app/a.py": text["app/a.py"].format(base),
            "app/b.py": text["app/b.py"].format(sub),
            "app/c.py": "from app.a import Base\nfrom app.b import Sub\n\n"
            "def go(base: Base, sub: Sub):\n"
            "    base.run('s')\n    sub.run('s')\n",
        },
        {
            path: text[path].format(new)
            for path, new in (("app/a.py", new_base), ("app/b.py", new_sub))
            if new is not None
        },
    )

    assert (
        sorted(
            {
                place.line
                for item in impact.items
                for place in item.places
                if place.path == "app/c.py"
            },
        )
        == lines
    )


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
        ("app/a.py", "changed in your working copy, not staged"),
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

    # Both imports are new lines, and still name what is gone.
    assert shown(impact.items) == [
        ("one", "was removed", ["app/b.py:1"]),
        ("two", "was removed", ["app/a.py:4"]),
    ]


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


GO = "class A{}:\n    def go(self): ...\n"


@pytest.mark.parametrize(
    "new",
    [
        "class A:\n    def __init__(self):\n        self.go = 1\n",
        "@dataclass\nclass A:\n    go: int = 1\n",
        "class A:\n    go = property(lambda self: 1)\n",
        "class A:\n    go: object\n",
        "class A:\n    go, b = 1, 2\n",
        "class A:\n    from app.other import go\n",
        "class A:\n    def run(self): ...\n    go = run\n",
        "class A:\n    def __getattr__(self, name): ...\n",
        "class A:\n    def __getattribute__(self, name): ...\n",
        "@register\nclass A:\n    x = 1\n",
        "class A(metaclass=Meta):\n    x = 1\n",
        # The same, one class further up.
        "class A(Base):\n    x = 1\n",
        "class A(Open):\n    x = 1\n",
        "class A(Made):\n    x = 1\n",
    ],
)
def test_a_method_that_the_class_may_still_have(new: str) -> None:
    top = (
        "from dataclasses import dataclass\n"
        "from x import Meta, register\n\n"
        "class Base:\n    def __init__(self):\n        self.go = 1\n\n"
        "class Open:\n    def __getattr__(self, name): ...\n\n"
        "class Made(metaclass=Meta): ...\n\n"
    )
    before = {
        "app/a.py": top + GO.format(""),
        "app/other.py": "def go(self): ...\n",
        "app/b.py": "from app.a import A\n\nA().go()\n",
    }

    assert impact_of(before, {"app/a.py": top + new}).items == ()

    # The same class without any of it has lost the method.
    gone = impact_of(before, {"app/a.py": top + "class A:\n    x = 1\n"})

    assert [item.name for item in gone.items] == ["A.go"]


@pytest.mark.parametrize(
    "old",
    [
        "@attr.s(auto_attribs=True)\nclass A:\n    a: int\n",
        "@with_constructor\nclass A: ...\n",
        "class A(metaclass=Meta): ...\n",
        "class A:\n    __init__ = make()\n",
    ],
)
def test_a_constructor_that_something_else_made(old: str) -> None:
    top = "import attr\nfrom x import Meta, make, with_constructor\n"
    impact = impact_of(
        {
            "app/a.py": top + old,
            "app/b.py": "from app.a import A\nA(1)\n",
        },
        {"app/a.py": top + "class A:\n    def __init__(self, a): ...\n"},
    )

    assert impact.items == ()


def test_an_import_that_may_fail_is_not_broken() -> None:
    user = (
        "try:\n    from app.tokens import count\n"
        "except {}:\n    count = None\n\ncount(1)\n"
    )
    impact = impact_of(
        {
            "app/tokens.py": TOKENS,
            "app/a.py": user.format("ImportError"),
            "app/b.py": user.format("(KeyError, ModuleNotFoundError)"),
            "app/c.py": user.format("KeyError"),
            "app/d.py": (
                "try:\n    import app.tokens\nexcept ImportError: ...\n"
            ),
        },
        {"app/tokens.py": None},
    )

    assert shown(impact.items) == [
        ("count", "was removed", ["app/c.py:2"]),
    ]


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


def test_a_class_below_is_no_call_of_the_constructor() -> None:
    base = "class Base:\n    def __init__(self, a{}): ...\n"
    users = (
        "from app.base import Base\n\n"
        "class One(Base): ...\n\n"
        "class Two(Base):\n"
        "    def __init__(self):\n"
        "        super().__init__(1)\n\n"
        "One(1)\n"
    )
    before = {"app/base.py": base.format(""), "app/users.py": users}
    impact = impact_of(before, {"app/base.py": base.format(", b")})

    assert shown(impact.items) == [
        ("Base(...)", 'now requires "b"', ["app/users.py:7", "app/users.py:9"]),
    ]

    # A class that is gone is one.
    gone = impact_of(before, {"app/base.py": "x = 1\n"})

    assert gone.items[0].places[0].more_uses == 2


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


@pytest.mark.parametrize(
    ("old", "new", "calls", "lines"),
    [
        ("a", "a, b", ["f(1)", "f(1, 2)", "f(1, b=2)", "f(*x)"], [2, 5]),
        ("a, b=1", "a", ["f(1)", "f(1, 2)", "f(1, b=2)", "f(1, **x)"], [3, 4, 5]),
        ("a, b", "a, c", ["f(1, 2)", "f(1, b=2)"], [3]),
        ("a, b", "b, a", ["f(1, 2)", "f(b=1, a=2)"], [2]),
        ("a, b", "a, /, b", ["f(1, 2)", "f(a=1, b=2)"], [3]),
        # One name for it, and one call that is not seen.
        ("a", "a, b", ["f(1, 2); f(1)"], [2]),
    ],
)
def test_calls_that_fit_are_not_listed(
    old: str,
    new: str,
    calls: list[str],
    lines: list[int],
) -> None:
    impact = impact_of(
        {
            "app/f.py": f"def f({old}): ...\n",
            "app/a.py": "from app.f import f\n" + "\n".join(calls),
        },
        {"app/f.py": f"def f({new}): ...\n"},
    )

    assert [
        place.line for item in impact.items for place in item.places
    ] == lines


@pytest.mark.parametrize("package", ["app/__init__.py", "app/front.py"])
@pytest.mark.parametrize(
    "offered",
    [
        "from app.tokens import count\n",
        "from app.tokens import number as count\n",
    ],
)
def test_a_name_that_a_file_no_longer_passes_on(
    package: str,
    offered: str,
) -> None:
    module = "app" if package == "app/__init__.py" else "app.front"
    before = {
        package: "import os\n" + offered,
        "app/tokens.py": TOKENS + "\nnumber = count\n",
        "app/user.py": f"from {module} import count\n\ncount(1)\n",
        "app/a.py": USER,
        "app/b.py": f"import {module}\nfrom {module} import other\n",
    }
    impact = impact_of(before, {package: "x = 1\n"})

    assert [
        (item.path, *entry)
        for item, entry in zip(impact.items, shown(impact.items), strict=True)
    ] == [(package, "count", "was removed", ["app/user.py:1"])]
    assert impact.items[0].places[0].is_import


def test_a_name_that_is_still_passed_on_or_that_nobody_imported() -> None:
    before = {
        "app/__init__.py": (
            "from app import tokens\nfrom app.tokens import count, cut\n"
        ),
        "app/tokens.py": TOKENS,
        # The module itself is still there.
        "app/user.py": "from app import tokens\nfrom app import cut\n",
    }

    for new in ("from app.tokens import cut\n", "from app.tokens import *\n"):
        assert impact_of(before, {"app/__init__.py": new}).items == ()


def test_all_names_that_a_package_no_longer_passes_on() -> None:
    impact = impact_of(
        {
            "app/__init__.py": "from app.tokens import *\n",
            "app/tokens.py": TOKENS,
            "app/user.py": "from app import count\nfrom app import never\n",
        },
        {"app/__init__.py": ""},
    )

    assert shown(impact.items) == [("count", "was removed", ["app/user.py:1"])]


@pytest.mark.parametrize(
    "offered",
    [
        'export { run } from "./a";\n',
        'export * from "./a";\n',
        'import { run } from "./a";\nexport { run };\n',
    ],
)
@pytest.mark.parametrize("file", ["index", "front"])
def test_a_typescript_name_that_is_no_longer_passed_on(
    file: str,
    offered: str,
) -> None:
    before = {
        "src/a.ts": TS,
        f"src/{file}.ts": offered,
        "src/b.ts": f'import {{ run }} from "./{file}";\n',
        "src/c.ts": 'import { run } from "./a";\n',
    }
    impact = impact_of(before, {f"src/{file}.ts": "export const x = 1;\n"})

    assert shown(impact.items) == [("run", "was removed", ["src/b.ts:1"])]


def test_files_that_lost_names_are_asked_about_together(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    joined: list[int] = []
    uses_with_old = Project.uses_with_old

    def counted(self: Project, old: Any, *rest: Any) -> Any:
        joined.append(len(old))

        return uses_with_old(self, old, *rest)

    monkeypatch.setattr(Project, "uses_with_old", counted)

    before = {
        **{f"app/m{n}.py": f"def lost{n}(): ...\n" for n in range(13)},
        "app/user.py": "".join(
            f"from app.m{n} import lost{n}\n" for n in range(13)
        ),
    }
    change = {f"app/m{n}.py": "x = 1\n" for n in range(13)}
    impact = impact_of(before, change)

    assert joined == [13]
    assert len(impact.items) == 13

    # One of them uses what another one lost.
    joined.clear()
    change["app/m1.py"] = "from app.m2 import lost2\n"
    impact = impact_of(before, change)

    assert sorted(joined) == [1, 12]
    assert [
        place.path
        for item in impact.items
        if item.name == "lost2"
        for place in item.places
    ] == ["app/m1.py", "app/user.py"]


def test_a_name_used_by_another_name() -> None:
    impact = impact_of(
        {
            "app/tokens.py": TOKENS,
            "app/mid.py": "from app.tokens import count as number\n",
            "app/user.py": "from app.mid import number\n\nnumber(1)\n",
        },
        {"app/tokens.py": "def cut(text): ...\n"},
    )

    assert shown(impact.items) == [
        ("count", "was removed", ["app/mid.py:1", "app/user.py:1"]),
    ]


def test_a_method_followed_through_a_file_that_changed_too() -> None:
    """What a file gives is asked of its new text, not of its old one."""

    before = {
        "app/a.py": "class A:\n    def go(self): ...\n    x = 1\n",
        "app/b.py": "from app.a import A\n\ndef make() -> A: ...\n\ndef old(): ...\n",
        "app/user.py": "from app.b import make, old\n\nmake().go()\n",
    }
    impact = impact_of(
        before,
        {
            "app/a.py": "class A:\n    x = 1\n",
            "app/b.py": "from x import B\n\ndef make() -> B: ...\n",
        },
    )

    assert [item.name for item in impact.items] == ["old"]


def test_through_does_not_depend_on_the_order_of_the_files() -> None:
    before = {
        "app/base.py": (
            "class Base:\n    def go(self): ...\n\n"
            "def run(x: Base):\n    x.go()\n"
        ),
        **{
            f"app/{name}.py": (
                f"from app.base import Base\n\nclass {name.upper()}(Base):\n"
                "    def go(self): ...\n"
            )
            for name in "abc"
        },
    }
    change = {
        f"app/{name}.py": before[f"app/{name}.py"].replace("self", "self, x")
        for name in "abc"
    }
    results = [
        impact_of(before, dict(items))
        for items in (list(change.items()), list(change.items())[::-1])
    ]

    assert results[0].items == results[1].items
    assert [(item.name, item.through) for item in results[0].items] == [
        ("Base.go", "A"),
    ]


@pytest.mark.parametrize(
    ("old", "new", "use", "what"),
    [
        ("def f(a): ...", "class f:\n    def __init__(self, a, b): ...", "f(1)", 'now requires "b"'),
        ("def f(a): ...", "class f:\n    def __init__(self, a): ...", "f(1)", None),
        (
            "class f:\n    def __init__(self, a): ...",
            "def f(a, b): ...",
            "f(1)",
            'now requires "b"',
        ),
        (
            "class A:\n    def f(self): ...",
            "class A:\n    @property\n    def f(self): ...",
            "A().f()",
            "is now a property",
        ),
        (
            "class A:\n    @property\n    def f(self): ...",
            "class A:\n    def f(self): ...",
            "A().f",
            "is now a method",
        ),
        (
            "class B:\n    def __init__(self, x, y): ...\n"
            "class A(B):\n    def __init__(self, x): ...",
            "class B:\n    def __init__(self, x, y): ...\nclass A(B): ...",
            "A(1)",
            'now requires "y"',
        ),
        (
            "class A(X):\n    def __init__(self, x): ...",
            "class A(X): ...",
            "A(1)",
            None,
        ),
    ],
)
def test_a_definition_that_became_something_else(
    old: str,
    new: str,
    use: str,
    what: str | None,
) -> None:
    impact = impact_of(
        {
            "app/a.py": "from x import X\n" + old,
            "app/b.py": f"from app.a import *\n\n{use}\n",
        },
        {"app/a.py": "from x import X\n" + new},
    )

    assert [(item.what, item.places[0].line) for item in impact.items] == (
        [(what, 3)] if what else []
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


def test_the_aliases_are_worked_out_once(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    asked = []

    def counting(*given: Any) -> aliases.Aliases:
        asked.append(given)

        return aliases.load_aliases(*given)

    monkeypatch.setattr("app.graph.snapshot.load_aliases", counting)
    monkeypatch.setattr(
        "app.graph.impact_project.load_aliases",
        counting,
        raising=False,
    )
    impact = impact_of(
        {
            "tsconfig.json": '{"compilerOptions": {"paths": {"@/*": ["./src/*"]}}}',
            "src/a.ts": TS,
            "src/b.ts": 'import { run } from "@/a";\n',
        },
        {"src/a.ts": "export const x = 1;\n"},
    )

    assert shown(impact.items) == [("run", "was removed", ["src/b.ts:1"])]
    assert len(asked) == 1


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


def test_a_name_imported_where_any_error_is_caught() -> None:
    """As in ``app/cli.py``: the handler is there for other errors."""

    impact = impact_of(
        {
            "app/report.py": "def printable(text): ...\n",
            "app/cli.py": (
                "def message(error):\n"
                "    try:\n"
                "        from app.report import printable\n"
                "    except Exception:\n"
                "        return None\n"
                "    return printable(str(error))\n"
            ),
        },
        {"app/report.py": "def readable(text): ...\n"},
    )

    assert shown(impact.items) == [
        ("printable", "was removed", ["app/cli.py:3"]),
    ]


@pytest.mark.parametrize("gone", [False, True])
@pytest.mark.parametrize(
    ("file", "source"),
    [
        ("src/index.ts", "./index"),
        ("src/index.ts", "."),
        ("src/part/index.ts", "./part"),
        ("src/part/index.ts", "./part/index"),
        ("src/front.ts", "./front"),
    ],
)
@pytest.mark.parametrize(
    "offered",
    [
        'export {{ default }} from "{}";\n',
        "export default function run() {{}}\n",
    ],
)
def test_a_default_that_is_no_longer_offered(
    offered: str,
    file: str,
    source: str,
    gone: bool,
) -> None:
    impact = impact_of(
        {
            "src/a.ts": "export default function run() {}\n",
            file: offered.format("../a" if "part" in file else "./a"),
            "src/b.ts": f'import go from "{source}";\n',
            "src/c.ts": 'import go from "./a";\n',
        },
        {file: None if gone else "export const x = 1;\n"},
    )

    assert [
        place.path for item in impact.items for place in item.places
    ] == ["src/b.ts"]


def test_a_name_that_was_imported_or_defined() -> None:
    impact = impact_of(
        {
            "app/tokens.py": TOKENS,
            "app/front.py": (
                "try:\n    from app.tokens import count\n"
                "except ImportError:\n    def count(text): ...\n"
            ),
            "app/user.py": "from app.front import count\n\ncount(1)\n",
        },
        {"app/front.py": "x = 1\n"},
    )

    assert shown(impact.items) == [
        ("count", "was removed", ["app/user.py:1"]),
    ]


def test_a_star_import_is_not_said_to_have_lost_something() -> None:
    impact = impact_of(
        {
            "app/__init__.py": (
                "from app.tokens import *\nx = 1\ndef other(): ...\n"
            ),
            "app/tokens.py": TOKENS,
            "app/user.py": "from app import *\n\nx\n",
            "app/a.py": "from app import other\n",
        },
        {"app/__init__.py": "x = 1\n"},
    )

    assert shown(impact.items) == [("other", "was removed", ["app/a.py:1"])]


@pytest.mark.parametrize(
    "offered",
    [
        "from app.tokens import count, cut\n",
        "from app.tokens import tally as count, cut\n",
        "from app.tokens import *\n",
    ],
)
def test_more_uses_are_those_of_the_name_alone(offered: str) -> None:
    impact = impact_of(
        {
            "app/__init__.py": offered,
            "app/tokens.py": (
                "def cut(): ...\n"
                f"def {'tally' if 'tally' in offered else 'count'}(): ...\n"
            ),
            "app/user.py": (
                "from app import count, cut\n\ncount()\ncut()\ncut()\n"
            ),
        },
        {"app/__init__.py": ""},
    )

    assert [
        (item.name, place.line, place.more_uses)
        for item in impact.items
        for place in item.places
    ] == [("count", 1, 1), ("cut", 1, 2)]


@pytest.mark.parametrize("gone", [False, True])
def test_two_files_that_lost_the_same_name(gone: bool) -> None:
    before = {
        "app/a.py": "def lost(): ...\n",
        "app/b.py": "def lost(): ...\n",
        "app/user.py": (
            "from app.a import *\nfrom app.b import *\n\nlost()\n"
        ),
    }
    new = None if gone else "x = 1\n"

    for order in (("app/a.py", "app/b.py"), ("app/b.py", "app/a.py")):
        impact = impact_of(before, dict.fromkeys(order, new))

        # Asked about together, only the last import would have the name.
        assert [
            (item.path, item.name, place.line)
            for item in impact.items
            for place in item.places
        ] == [
            ("app/a.py", "lost", 1 if gone else 4),
            ("app/b.py", "lost", 2 if gone else 4),
        ]


def test_groups_do_not_depend_on_the_order_of_the_files(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    joined: list[list[str]] = []
    uses_with_old = Project.uses_with_old

    def noted(self: Project, old: Any, *rest: Any) -> Any:
        joined.append(sorted(old))

        return uses_with_old(self, old, *rest)

    monkeypatch.setattr(Project, "uses_with_old", noted)

    names = ("a", "b", "c")
    before = {
        **{f"app/{name}.py": f"def lost_{name}(): ...\n" for name in names},
        "app/user.py": "".join(
            f"from app.{name} import lost_{name}\n" for name in names
        ),
    }
    change = {f"app/{name}.py": "x = 1\n" for name in names}
    change["app/b.py"] = "from app.a import lost_a\n"
    impacts = [
        impact_of(before, {path: change[path] for path in order})
        for order in (sorted(change), sorted(change, reverse=True))
    ]

    assert joined[: len(joined) // 2] == joined[len(joined) // 2 :]
    assert impacts[0] == impacts[1]


GUARDED = "try:\n    from app.t import count\nexcept ImportError:\n    count = None\n"


@pytest.mark.parametrize(
    ("rest", "lines"),
    [
        ("import app.t\n\ncount = app.t.count(1)  # count\n", [2]),
        ("import app.t\n", [2]),
        ("from app import t\n\nt.count(1)\n", [2]),
        ("\ndef f():\n    from app.t import count\n    count(1)\n", [2]),
        ("from app.front import count as c\nc(1)\n", [2]),
        ("from app.t import other\n\ncount(1)\n", []),
        ("\nalias = count\nalias(1)\n", []),
    ],
)
def test_a_guarded_import_beside_another_one(
    rest: str,
    lines: list[int],
) -> None:
    """If any import of it is broken, the guarded ones say nothing."""

    impact = impact_of(
        {
            "app/__init__.py": "",
            "app/front.py": "from app.t import count\n",
            "app/t.py": "def count(n): ...\ndef other(n): ...\n",
            "app/user.py": GUARDED + rest,
        },
        {"app/t.py": "def other(n): ...\n"},
    )

    assert [
        place.line
        for item in impact.items
        for place in item.places
        if place.path == "app/user.py"
    ] == lines


def test_a_guarded_import_of_a_file_that_is_gone_beside_another_one() -> None:
    impact = impact_of(
        {
            "app/__init__.py": "",
            "app/t.py": "def count(n): ...\n",
            "app/user.py": GUARDED + "import app.t\n",
        },
        {"app/t.py": None},
    )

    assert shown(impact.items) == [("count", "was removed", ["app/user.py:2"])]


@pytest.mark.parametrize(
    ("user", "new", "lines"),
    [
        ("import app.t\n{}app.t.count(1)", "def other(): ...\n", [6]),
        ("from app import t\n{}t.count(1)", "def other(): ...\n", [6]),
        ("import app.t as z\n{}z.count(1)", "def other(): ...\n", [6]),
        ("import app.t as z\n{}z.count(1)", None, []),
        ("from app.front import count\n{}count(1)", "def other(): ...\n", []),
        ("from app.front import count\n{}count(1)", None, []),
        ("from app.t import Foo\n{}Foo().m()", "class Foo: ...\n", [6]),
    ],
)
def test_a_guarded_import_that_works_or_fails(
    user: str,
    new: str | None,
    lines: list[int],
) -> None:
    before = {
        "app/__init__.py": "",
        "app/front.py": "from app.t import count\n",
        "app/t.py": (
            "def count(n): ...\nclass Foo:\n    def m(self): ...\n"
        ),
        "app/user.py": (
            "try:\n    " + user.format("except ImportError:\n    x = 1\n\n")
        ),
    }
    impact = impact_of(before, {"app/t.py": new})

    assert [
        place.line
        for item in impact.items
        for place in item.places
        if place.path == "app/user.py"
    ] == lines


@pytest.mark.parametrize(("new", "listed"), [("x = 1\n", True), (None, False)])
def test_a_guard_for_a_missing_module_alone(
    new: str | None,
    listed: bool,
) -> None:
    impact = impact_of(
        {
            "app/t.py": "def count(n): ...\n",
            "app/user.py": GUARDED.replace("ImportE", "ModuleNotFoundE"),
        },
        {"app/t.py": new},
    )

    assert bool(impact.items) is listed
