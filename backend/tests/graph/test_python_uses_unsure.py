"""Code that looks like a use of a definition but means something else."""

import pytest

from app.graph.snapshot import Snapshot
from tests.graph.test_python_uses import graph, places

LIB = """
class Foo:
    def m(self): ...
class Bar:
    def m(self): ...
class Base:
    def __init__(self, a=1): ...
    def m(self): ...
def run(): ...
"""


def read(source: str, **others: str) -> Snapshot:
    """``source`` as main.py, below one line that imports everything."""

    return graph(
        {
            "lib.py": LIB,
            "main.py": f"from lib import Bar, Base, Foo, run\n{source}\n",
            **{f"{name}.py": text for name, text in others.items()},
        },
    )


def lines(snapshot: Snapshot, path: str, name: str) -> list[int]:
    return [
        line
        for user, line, kind in places(snapshot, path, name)
        if user == "main.py" and kind != "import"
    ]


# Names of a class body


@pytest.mark.parametrize("parameters", ["", "[T]"])
@pytest.mark.parametrize(
    ("body", "line"),
    [
        ("def f{T}(self, x: Foo): x.m()", 5),
        ("def f{T}(self) -> Foo: ...\n(A().f()).m()", 6),
        ("async def f{T}(self, *x: Foo): x[0].m()", 5),
    ],
)
def test_annotations_see_the_names_of_the_class(
    parameters: str,
    body: str,
    line: int,
) -> None:
    snapshot = read(
        "class A:\n    class Foo:\n        def m(self): ...\n    "
        + body.replace("{T}", parameters),
    )

    assert lines(snapshot, "main.py", "A.Foo.m") == [line]
    assert lines(snapshot, "lib.py", "Foo.m") == []


@pytest.mark.parametrize("parameters", ["", "[T]"])
def test_bases_see_the_names_of_the_class(parameters: str) -> None:
    snapshot = read(
        "class A:\n    class Foo: ...\n"
        f"    class S{parameters}(Foo):\n        x: Foo",
    )

    assert places(snapshot, "main.py", "A.Foo") == [("main.py", 4, "base")]
    # Inside S, the names of A are not visible any more.
    assert lines(snapshot, "lib.py", "Foo") == [5]


# Decorators


@pytest.mark.parametrize(
    ("decorator", "found"),
    [
        ("functools.lru_cache", True),
        ("functools.lru_cache(maxsize=1)", True),
        ("cache", True),
        ("override", True),
        ("abstractmethod", True),
        ("pytest.fixture", True),
        ("app.get('/x')", False),
        ("unknown", False),
        ("unknown(1)", False),
        ("make_bar", False),
        ("make_bar_maker", False),
        ("make_foo_maker", True),
        ("unstated", False),
        ("same", True),
        ("same_call", True),
        ("same_with(1)", True),
        ("same_call_with(1)", True),
    ],
)
def test_a_decorator_may_change_what_a_call_gives(
    decorator: str,
    found: bool,
) -> None:
    snapshot = read(
        f"""\
from typing import Callable, ParamSpec, TypeVar
import functools, pytest
from functools import cache
from abc import abstractmethod
from typing import override
T = TypeVar("T")
P = ParamSpec("P")
def make_bar(f) -> Bar: ...
def make_bar_maker(f) -> Callable[[], Bar]: ...
def make_foo_maker(f) -> Callable[[], Foo]: ...
def unstated(f): ...
def same(f: T) -> T: ...
def same_call(f: Callable[P, T]) -> Callable[P, T]: ...
def same_with(n) -> Callable[[T], T]: ...
def same_call_with(n) -> Callable[[Callable[P, T]], Callable[P, T]]: ...
class A:
    @{decorator}
    def go(self) -> Foo: ...
A().go().m()""",
    )

    assert lines(snapshot, "main.py", "A.go") == [20]
    assert lines(snapshot, "lib.py", "Foo.m") == ([20] if found else [])


def test_a_project_decorator_named_like_a_known_one() -> None:
    snapshot = read(
        "def cache(f): ...\n@cache\ndef go() -> Foo: ...\ngo().m()",
    )

    assert lines(snapshot, "main.py", "go") == [5]
    assert lines(snapshot, "lib.py", "Foo.m") == []


# Classes


@pytest.mark.parametrize("other", ["threading.Thread", "make()", "Missing"])
def test_a_base_from_elsewhere_may_have_the_method(other: str) -> None:
    snapshot = read(
        f"import threading\nclass T({other}, Base):\n"
        "    def own(self): super().m()\nT().m()\nT().own()",
    )

    assert lines(snapshot, "lib.py", "Base.m") == []
    assert lines(snapshot, "lib.py", "Base.__init__") == []
    assert lines(snapshot, "main.py", "T.own") == [6]


@pytest.mark.parametrize(
    "bases",
    [
        "Base, threading.Thread",
        "ABC, Base",
        "typing.Protocol, Base",
        "Generic[T], Base",
        "object, Base",
    ],
)
def test_bases_that_hide_nothing(bases: str) -> None:
    snapshot = read(
        "import threading, typing\nfrom abc import ABC\n"
        f"from typing import Generic\nclass T({bases}): ...\nT().m()",
    )

    assert lines(snapshot, "lib.py", "Base.m") == [6]


@pytest.mark.parametrize(
    ("decorator", "found"),
    [
        ("dataclass", []),
        ("dataclasses.dataclass(frozen=True)", []),
        ("dataclass(init=False)", [5]),
        ("final", [5]),
    ],
)
def test_a_dataclass_has_an_init_of_its_own(
    decorator: str,
    found: list[int],
) -> None:
    snapshot = read(
        f"import dataclasses\n@{decorator}\nclass D(Base): ...\nD(1)",
    )

    assert lines(snapshot, "lib.py", "Base.__init__") == found
    assert lines(snapshot, "main.py", "D") == [5]


def test_private_names_belong_to_the_class_they_are_written_in() -> None:
    snapshot = read(
        """\
class A:
    def __p(self): ...
    def f(self): self.__p()
    def g(self, b: "B"): b.__p()
class B(A):
    def f(self): self.__p()
A().__p()""",
    )

    assert lines(snapshot, "main.py", "A.__p") == [4, 5]


@pytest.mark.parametrize(
    ("source", "found"),
    [
        ("class S:\n    def go(self): ...\n    def f(self, x): self.go = x", []),
        ("class S:\n    def go(self): ...\n    go = run", []),
        ("class S:\n    def go(self): ...\n    go = keep(go)", [5, 6]),
    ],
)
def test_something_else_assigned_over_a_method(
    source: str,
    found: list[int],
) -> None:
    snapshot = read(f"{source}\n    pass\nS().go()")

    assert sorted(
        line
        for line in lines(snapshot, "main.py", "S.go")
        if line > 3
    ) == ([4, 6] if found else [])


@pytest.mark.parametrize(
    ("source", "name", "found"),
    [
        ("def go(): ...\ngo = Foo\ngo()", "go", False),
        ("def go(): ...\ngo = keep(go)\ngo()", "go", True),
    ],
)
def test_something_else_assigned_over_a_function(
    source: str,
    name: str,
    found: bool,
) -> None:
    assert (4 in lines(read(source), "main.py", name)) is found


@pytest.mark.parametrize("prefix", ["def go(", "def go(self"])
@pytest.mark.parametrize(("second", "found"), [("Foo", [5]), ("Bar", [])])
def test_a_function_defined_twice(
    prefix: str,
    second: str,
    found: list[int],
) -> None:
    pair = f"{prefix}) -> Foo: ...\n", f"{prefix}) -> {second}: ...\n"

    if "self" in prefix:
        source = f"class A:\n    {pair[0]}    {pair[1]}A().go().m()"

    else:
        source = f"{pair[0]}{pair[1]}\ngo().m()"

    snapshot = read(source)

    assert lines(snapshot, "lib.py", "Foo.m") == found
    assert lines(
        snapshot,
        "main.py",
        "A.go" if "self" in prefix else "go",
    ) == [5]


# import *


def test_all_says_what_a_star_import_brings() -> None:
    a = '__all__ = ["z", "_w"]\ndef run2(): ...\nz = 1\ndef _w(): ...'
    snapshot = graph(
        {
            "a.py": a,
            "b.py": "def run2(): ...",
            "main.py": "from b import *\nfrom a import *\nrun2()\n_w()",
        },
    )

    assert places(snapshot, "a.py", "run2") == []
    assert places(snapshot, "b.py", "run2") == [("main.py", 3, "call")]
    assert places(snapshot, "a.py", "_w") == [("main.py", 4, "call")]


def test_the_last_star_import_wins() -> None:
    snapshot = graph(
        {
            "a.py": "def go(): ...",
            "b.py": "def go(): ...",
            "main.py": "from a import *\nfrom b import *\ngo()",
        },
    )

    assert places(snapshot, "a.py", "go") == []
    assert places(snapshot, "b.py", "go") == [("main.py", 3, "call")]


def test_a_star_import_beside_a_name_is_unsure() -> None:
    snapshot = read("from other import *\nrun()", other="def run(): ...")

    assert lines(snapshot, "lib.py", "run") == []
    assert lines(snapshot, "other.py", "run") == []


def test_a_long_chain_of_star_imports_is_followed() -> None:
    files = {
        f"m{number}.py": f"from m{number + 1} import *"
        for number in range(1500)
    }
    files["m1500.py"] = "def end(): ..."
    files["main.py"] = "from m0 import *\nend()"

    assert places(graph(files), "m1500.py", "end") == [("main.py", 2, "call")]


# Containers


@pytest.mark.parametrize(
    ("source", "found"),
    [
        ("def f(d: dict[str, Foo]): d.get('x', Bar()).m()", []),
        ("def f(d: dict[str, Foo], y): d.get('x', y).m()", []),
        ("def f(d: dict[str, Foo]): d.get('x', None).m()", [2]),
        ("def f(d: dict[str, Foo]): d.get('x', Foo()).m()", [2]),
        ("def f(d: dict[str, Foo]): d.get('x').m()", [2]),
        ("def f(xs): (*xs, Foo(), 1)[1].m()", []),
        ("def f(xs: list[Foo]): (*xs, Foo())[1].m()", [2]),
        ("def f(xs: list[Foo]): [*xs][0].m()", [2]),
        ("def f(d: dict[str, Foo]): {**d}['a'].m()", [2]),
        ("def f(d: dict[str, Foo]): {**d, 'a': Bar()}['a'].m()", []),
        (
            "def f(d: dict[str, Foo]):"
            " [z.m() for v in {**d}.values() for z in v.values()]",
            [],
        ),
    ],
)
def test_what_a_container_gives(source: str, found: list[int]) -> None:
    assert lines(read(source), "lib.py", "Foo.m") == found


# Tests


@pytest.mark.parametrize(
    "source",
    [
        '@pytest.mark.parametrize("client", [1])\nclass TestX:\n'
        "    def test_a(self, client): ...",
        '@pytest.mark.parametrize(argnames="client", argvalues=[1])\n'
        "def test_a(client): ...",
        '@pytest.mark.parametrize(argnames=("x", "client"), argvalues=[1])\n'
        "def test_a(client, x): ...",
        'pytestmark = pytest.mark.parametrize("client", [1])\n'
        "def test_a(client): ...",
        'def test_a(client): ...\npytestmark = [pytest.mark.slow,'
        ' pytest.mark.parametrize("client", [1])]',
        "class TestX:\n"
        '    pytestmark = [pytest.mark.parametrize("client", [1])]\n'
        "    def test_a(self, client): ...",
        "def test_a(client=None): ...",
        "def test_a(*, client=None): ...",
        "def outer():\n    def test_a(client): ...\n    test_a(1)",
        "def outer():\n    @pytest.fixture\n    def a(client): ...",
    ],
)
def test_a_parameter_that_no_fixture_fills(source: str) -> None:
    snapshot = read(
        f"import pytest\n{source}",
        conftest="import pytest\n@pytest.fixture\ndef client(): ...",
    )

    assert places(snapshot, "conftest.py", "client") == []


def test_marks_that_ask_for_a_fixture() -> None:
    snapshot = read(
        """\
import pytest
pytestmark = pytest.mark.usefixtures("client")
@pytest.mark.usefixtures("client")
class TestA:
    pytestmark = [pytest.mark.usefixtures("client")]
@pytest.mark.parametrize("client", [1], indirect=True)
def test_a(client): ...""",
        conftest="import pytest\n@pytest.fixture\ndef client(): ...",
    )

    assert lines(snapshot, "conftest.py", "client") == [3, 4, 6, 8]


@pytest.mark.parametrize(
    ("call", "found"),
    [
        ('patch("lib.run")', True),
        ('mock.patch("lib.run")', True),
        ('unittest.mock.patch("lib.run")', True),
        ('mocker.patch("lib.run")', True),
        ('session_mocker.patch("lib.run")', True),
        ('mocker.patch.object(lib, "run")', True),
        ('client.patch("lib.run")', False),
        ('self.http.patch("lib.run")', False),
        ('api.patch.object(lib, "run")', False),
    ],
)
def test_only_a_patch_of_a_test_library_counts(call: str, found: bool) -> None:
    snapshot = read(f"import lib\ndef test_a(): {call}")

    assert lines(snapshot, "lib.py", "run") == ([3] if found else [])


def test_a_method_named_like_a_type_is_not_that_type() -> None:
    snapshot = read(
        "class A:\n    def list(self) -> list[Foo]: ...\n"
        "    def all(self) -> list[Foo]: ...\n"
        "A().all()[0].m()\nA().list()[0].m()",
    )

    assert lines(snapshot, "lib.py", "Foo.m") == [5, 6]
    assert lines(snapshot, "main.py", "A.list") == [6]


def test_a_property_is_not_replaced_by_its_setter() -> None:
    snapshot = read(
        """\
class A:
    def __init__(self, x): self.go = x
    @property
    def go(self) -> Foo: ...
    @go.setter
    def go(self, x): ...
A(1).go.m()""",
    )

    assert lines(snapshot, "main.py", "A.go") == [3, 8]
    assert lines(snapshot, "lib.py", "Foo.m") == [8]
