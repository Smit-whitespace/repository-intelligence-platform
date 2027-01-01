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


# Objects of exactly one class


KINDS = """\
class A:
    def go(self): ...
    def same(self) -> "A": ...
class B(A):
    def go(self): ...
"""


@pytest.mark.parametrize(
    ("source", "found"),
    [
        ("A().go()", False),
        ("def f():\n    a = A()\n    a.go()", False),
        ("def f():\n    a = None\n    a = A()\n    a.go()", False),
        ("def f(x):\n    a = A() if x else A()\n    a.go()", False),
        ("def f():\n    a, b = A(), 1\n    a.go()", False),
        ("def f():\n    a = b = A()\n    b.go()", False),
        ("def f():\n    if (a := A()):\n        a.go()", False),
        # Any of these may be a B.
        ("def f(a: A):\n    a.go()", True),
        ("def f(a: A):\n    a = A()\n    a.go()", True),
        ("def f(a: A | None = None):\n    a = a or A()\n    a.go()", True),
        ("def f(c: A):\n    a = A()\n    a = c\n    a.go()", True),
        ("def f():\n    a = A()\n    a = a.same()\n    a.go()", True),
        ("def f(c: A, x):\n    a = A() if x else c\n    a.go()", True),
        ("def f(c: type[A]):\n    c().go()", True),
        ("def f():\n    A().same().go()", True),
        ("def f():\n    xs = [A()]\n    fill(xs)\n    xs[0].go()", True),
        ("def f():\n    xs = list((A(),))\n    fill(xs)\n    xs[0].go()", True),
        ("def f():\n    d = {1: A()}\n    fill(d)\n    d[1].go()", True),
        # Another file may put something else in these.
        ("a = A()\na.go()", True),
        ("a = A()\ndef f():\n    a.go()", True),
        (
            "class C:\n    def __init__(self): self.a = A()\n"
            "    def f(self): self.a.go()",
            True,
        ),
        ("class C:\n    a = A()\n    def f(self): self.a.go()", True),
    ],
)
def test_an_object_just_made_has_exactly_that_class(
    source: str,
    found: bool,
) -> None:
    snapshot = graph(
        {"kinds.py": KINDS, "main.py": f"from kinds import A\n{source}\n"},
    )

    assert len(places(snapshot, "kinds.py", "A.go")) == 1
    assert [
        use.through for use in snapshot.uses_of(("kinds.py", "B.go"))
    ] == (["A"] if found else [])


def test_a_class_made_anew_by_a_decorator_may_be_another() -> None:
    kinds = KINDS.replace("class A:", "@registered\nclass A:")
    snapshot = graph(
        {"kinds.py": kinds, "main.py": "from kinds import A\nA().go()"},
    )

    assert len(places(snapshot, "kinds.py", "B.go")) == 1


def test_an_exact_and_an_ordinary_object_are_of_one_class() -> None:
    snapshot = read(
        """\
def f(foo: Foo, pair: tuple[Foo, int], x):
    a = (Foo(), 1) if x else pair
    a[0].m()
    b = [Foo(), foo]
    b[0].m()
    c = {1: Foo()} if x else {1: foo}
    c[1].m()""",
    )

    assert lines(snapshot, "lib.py", "Foo.m") == [4, 6, 8]


# Kinds


@pytest.mark.parametrize(
    "stated",
    [
        "def f(x: Outer.Inner): ...",
        "def f() -> Outer.Inner: ...",
        "x: Outer.Inner",
        "x: list[Outer.Inner]",
        "x: 'Outer.Inner'",
        "x: Outer.Inner.Last | None",
    ],
)
def test_every_name_in_a_type_is_used_as_a_type(stated: str) -> None:
    snapshot = graph(
        {
            "main.py": "class Outer:\n    class Inner:\n"
            f"        class Last: ...\n{stated}\n",
        },
    )

    assert places(snapshot, "main.py", "Outer") == [("main.py", 4, "type")]
    assert places(snapshot, "main.py", "Outer.Inner") == [
        ("main.py", 4, "type"),
    ]


def test_a_parameter_specification_is_used_as_a_type() -> None:
    snapshot = graph(
        {
            "main.py": """\
from typing import ParamSpec
P = ParamSpec("P")
def f(*args: P.args, **kwargs: P.kwargs): ...
""",
        },
    )

    assert places(snapshot, "main.py", "P") == [("main.py", 3, "type")]


# Inherited properties


@pytest.mark.parametrize(
    ("bases", "own", "found"),
    [
        ("A", "", [9, 11]),
        ("Middle", "", [9, 11]),
        # What the class body has replaces the property.
        ("A", "size = 3", []),
        ("A", "size: int", []),
        # Another package's class may have it first.
        ("Unknown, A", "", []),
    ],
)
def test_a_value_on_self_does_not_hide_an_inherited_property(
    bases: str,
    own: str,
    found: list[int],
) -> None:
    snapshot = graph(
        {
            "main.py": f"""\
class A:
    @property
    def size(self) -> "A": ...
    @size.setter
    def size(self, value): ...
class Middle(A):
    def other(self): self.size = 2
class B({bases}):
    def __init__(self, x): self.size = x
    {own or "pass"}
B(1).size""",
        },
    )

    assert [
        use.line
        for use in snapshot.uses_of(("main.py", "A.size"))
        if use.line > 7
    ] == found


def test_a_value_on_self_hides_an_inherited_method() -> None:
    snapshot = read(
        "class C(Foo):\n    def __init__(self, x): self.m = x\nC(1).m()",
    )

    assert lines(snapshot, "lib.py", "Foo.m") == []


# __all__


def star(written: str, main: str) -> dict[str, list[int]]:
    """The lines of main.py that use each ``go``, ``open`` or ``_p``.

    ``written`` is what a.py does with its ``__all__``.
    """

    names = "def go(): ...\ndef open(): ...\ndef _p(): ...\ndef z(): ...\n"
    snapshot = graph(
        {
            "a.py": f"{names}{written}\n",
            "b.py": "def go(): ...",
            "main.py": main,
        },
    )

    return {
        f"{path}:{name}": found
        for path in ("a.py", "b.py", "main.py")
        for name in ("go", "open", "_p", "z")
        if (
            found := [
                line
                for _, line, kind in places(snapshot, path, name)
                if kind == "call"
            ]
        )
    }


KNOWN = [
    '__all__ = ["z"]\n__all__.append("_p")',
    '__all__ = ["z"]\n__all__.extend(["_p"])',
    '__all__ = ["z"]\n__all__.extend(("_p",))',
    '__all__ = ["z"]\n__all__.insert(0, "_p")',
    '__all__ = ["z"]\n__all__ += ["_p"]',
    '__all__ = ["z"]\n__all__ = __all__ + ["_p"]',
    '__all__ = ["z"] + ["_p"]',
    '__all__ = ["z", "go", "_p"]\n__all__.remove("go")',
    '__all__: list[str] = ["_p"]\n__all__.append("z")',
    'if x:\n    __all__ = ["go"]\n__all__ = ["z", "_p"]',
]
NOT_COMPLETE = [
    '__all__ = ["z", "_p"]\n__all__.extend(x)',
    '__all__ = ["z", "_p"]\n__all__.append(x)',
    '__all__ = ["z", "_p"]\n__all__ += x',
    '__all__ = ["z", "_p"] + x.__all__',
    '__all__ = ["z", "_p", *x.__all__]',
    '__all__ = ["z", "_p"]\nif x:\n    __all__ += ["go"]',
    '__all__ = ["z", "_p"]\nif x:\n    __all__.append("go")',
    '__all__ = ["z", "_p"]\ntry:\n    __all__.append("go")\nexcept E: ...',
    '__all__ = ["z", "_p"]\nfor name in x:\n    __all__.append(name)',
    'def add(f): __all__.append(f)\n__all__ = ["z", "_p"]',
]


@pytest.mark.parametrize("written", [*KNOWN, *NOT_COMPLETE])
def test_a_name_that_all_does_not_surely_have(written: str) -> None:
    both = star(written, "from b import *\nfrom a import *\ngo()")

    assert both == ({"b.py:go": [3]} if written in KNOWN else {})
    assert star(written, "from a import *\nopen()") == {}
    assert star(written, "def go(): ...\nfrom a import *\ngo()") == {
        "main.py:go": [3],
    }
    assert star(written, "from b import go\nfrom a import *\ngo()") == {
        "b.py:go": [3],
    }
    assert star(written, "from a import *\n_p()\nz()") == {
        "a.py:_p": [2],
        "a.py:z": [3],
    }


@pytest.mark.parametrize(
    "written",
    [
        '__all__ = ["z"]\n__all__.append("go")',
        '__all__ = ["z"]\n__all__ += ("go",)',
        '__all__ = ["go"] + x.__all__',
        '__all__ = x\n__all__.append("go")',
        '__all__ = ["go"]\n__all__ += x',
        'from x import __all__\n__all__ += ["go"]',
    ],
)
def test_a_name_that_all_surely_has(written: str) -> None:
    assert star(written, "from b import *\nfrom a import *\ngo()") == {
        "a.py:go": [3],
    }
    assert star(written, "from a import *\ndef go(): ...\ngo()") == {
        "main.py:go": [3],
    }
    # It replaces these, so they are not used.
    assert "main.py:go" not in star(
        written,
        "def go(): ...\nfrom a import *\ngo()",
    )
    assert "b.py:go" not in star(
        written,
        "from b import go\nfrom a import *\ngo()",
    )


@pytest.mark.parametrize(
    "written",
    [
        '__all__ = ["go"]\n__all__.remove(x)',
        '__all__ = ["go"]\ndel __all__[0]',
        '__all__ = ["go"]\n__all__[0] = "z"',
        '__all__ = ["go"]\n__all__.pop()',
        '__all__ = ["go"]\n__all__.clear()',
        '__all__ = ["go"]\nif x:\n    __all__.remove("go")',
        '__all__ = ["go"]\nif x:\n    __all__ = ["z"]',
        "from x import __all__",
        "__all__ = sorted(x)",
    ],
)
def test_a_name_that_may_have_left_all_is_not_surely_there(
    written: str,
) -> None:
    assert star(written, "from b import *\nfrom a import *\ngo()") == {}


def test_an_unsure_name_further_down_is_unsure_too() -> None:
    snapshot = graph(
        {
            "a.py": "from c import *\n__all__ = x",
            "b.py": "def go(): ...\ndef other(): ...",
            "c.py": "def go(): ...",
            "main.py": "from b import *\nfrom a import *\ngo()\nother()",
        },
    )

    assert places(snapshot, "b.py", "go") == []
    assert places(snapshot, "c.py", "go") == []
    # Nothing that ``a`` reaches has this name.
    assert places(snapshot, "b.py", "other") == [("main.py", 4, "call")]


def test_a_name_like_a_builtin_that_a_star_may_bring() -> None:
    snapshot = read(
        "from other import *\ndef f(xs: list[Foo]): list(xs)[0].m()",
        other="__all__ = x\ndef list(xs): ...",
    )

    assert lines(snapshot, "lib.py", "Foo.m") == []


@pytest.mark.parametrize(
    "read_only",
    [
        "print(len(__all__), __all__[0], sorted(__all__))",
        '__all__ += ["w"]',
        "for name in __all__: print(name)",
    ],
)
def test_reading_all_leaves_it_known(read_only: str) -> None:
    snapshot = graph(
        {
            "a.py": f'__all__ = ["z"]\nz = 1\ndef go(): ...\n{read_only}\n',
            "main.py": "from a import *\ngo()",
        },
    )

    assert places(snapshot, "a.py", "go") == []


# Classes that are kept somewhere


HELD = """\
class A:
    @classmethod
    def make(cls) -> "A": ...
    def go(self): ...
    class Inner:
        def run(self): ...
class B(A):
    @classmethod
    def make(cls) -> "A": ...
    def go(self): ...
class Last(A.Inner):
    def run(self): ...
"""


@pytest.mark.parametrize(
    ("source", "found"),
    [
        ("class C:\n    k = A\n    def f(self): self.k().go()", True),
        (
            "class C:\n    def __init__(self): self.k = A\n"
            "    def f(self): self.k().go()",
            True,
        ),
        ("def f(self):\n    ks = {1: A}\n    ks[1]().go()", True),
        ("def f(self):\n    ks = [A]\n    ks[0]().go()", True),
        ("def f(self):\n    ks = [A]\n    for k in ks: k().go()", True),
        ("K = A\nK().go()", True),
        ("KS = (A,)\nKS[0]().go()", True),
        ("class C:\n    k = A\ndef f():\n    k = C.k\n    k().go()", True),
        ("def f():\n    k = A\n    k().go()", False),
        ("import held\nheld.A().go()", False),
        ("def f(x):\n    k = A if x else A\n    k().go()", False),
    ],
)
def test_a_class_kept_where_it_can_be_replaced_makes_any_object(
    source: str,
    found: bool,
) -> None:
    snapshot = graph(
        {"held.py": HELD, "main.py": f"from held import A\n{source}\n"},
    )

    assert len(places(snapshot, "held.py", "A.go")) == 1
    assert len(places(snapshot, "held.py", "B.go")) == int(found)


def test_a_method_of_a_class_that_is_kept_gains_no_uses() -> None:
    snapshot = graph(
        {
            "held.py": HELD,
            "main.py": "from held import A\nclass C:\n    k = A\n"
            "    def f(self): self.k.make()",
        },
    )

    assert len(places(snapshot, "held.py", "A.make")) == 1
    assert places(snapshot, "held.py", "B.make") == []


@pytest.mark.parametrize(
    ("source", "found"),
    [
        ("A.Inner().run()", False),
        # A class below A may have an Inner of its own.
        ("def f(a: A): a.Inner().run()", True),
    ],
)
def test_a_class_inside_a_class(source: str, found: bool) -> None:
    snapshot = graph(
        {"held.py": HELD, "main.py": f"from held import A\n{source}"},
    )

    assert len(places(snapshot, "held.py", "A.Inner.run")) == 1
    assert len(places(snapshot, "held.py", "Last.run")) == int(found)


@pytest.mark.parametrize(
    ("before", "base", "body", "found"),
    [
        ("", "", "def __new__(cls): ...", True),
        ("class Top:\n    def __new__(cls): ...", "Top", "", True),
        (
            "class M(type):\n    def __call__(cls): ...\n"
            "class Top(metaclass=M): ...",
            "Top",
            "",
            True,
        ),
        (
            "class N(type):\n    def __call__(cls): ...\n"
            "class M(N): ...\nclass Top(metaclass=M): ...",
            "Top",
            "",
            True,
        ),
        ("class Top(metaclass=lib.M): ...", "Top", "", True),
        ("class M(type): ...\nclass Top(metaclass=M): ...", "Top", "", False),
        ("class Top(metaclass=ABCMeta): ...", "Top", "", False),
        ("@registered\nclass Top: ...", "Top", "", False),
        ("class Top: ...", "Top", "", False),
    ],
)
def test_a_class_whose_call_may_give_another_object(
    before: str,
    base: str,
    body: str,
    found: bool,
) -> None:
    snapshot = graph(
        {
            "main.py": f"""\
from abc import ABCMeta
import lib
{before}
class A({base}):
    {body or "pass"}
    def go(self): ...
class B(A):
    def go(self): ...
A().go()""",
        },
    )

    assert len(places(snapshot, "main.py", "A.go")) == 1
    assert len(places(snapshot, "main.py", "B.go")) == int(found)


def test_a_cached_property_is_hidden_by_a_value_on_self() -> None:
    snapshot = graph(
        {
            "main.py": """\
from functools import cached_property
class A:
    @cached_property
    def size(self) -> int: ...
class B(A):
    def __init__(self): self.size = 1
    def f(self): return self.size
def g(a: A): a.size
""",
        },
    )

    assert [
        (use.line, use.through)
        for use in snapshot.uses_of(("main.py", "A.size"))
    ] == [(8, None)]
