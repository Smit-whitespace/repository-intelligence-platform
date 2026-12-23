"""Tests for what a Python call is seen to give."""

import pytest

from app.graph.snapshot import Readings, build_snapshot
from app.graph.uses import CallShape

SERVICE = """
from x import inject
from functools import cache

def run(a, b=1): ...

@cache
def kept(a): ...

@inject
def changed(a): ...

class Service:
    def __init__(self, a): ...
    def go(self, a): ...
    @classmethod
    def make(cls, a): ...
    @staticmethod
    def plain(a): ...

class Below(Service):
    def __init__(self):
        super().__init__(1)
        Service.__init__(self, 1)

@inject
class Remade:
    def __init__(self, a): ...
"""


def shapes(name: str, code: str) -> list[CallShape | None]:
    snapshot = build_snapshot(
        {
            "a.py": SERVICE,
            "b.py": "import a\nfrom a import *\n" + code,
        },
        Readings(),
    )

    return [
        use.call
        for use in snapshot.uses_of(("a.py", name))
        if use.path == "b.py" and use.kind == "call"
    ]


@pytest.mark.parametrize(
    ("name", "code", "shape"),
    [
        ("run", "run(1, b=2)", CallShape(1, frozenset({"b"}))),
        ("run", "a.run(1, 2)", CallShape(2)),
        ("run", "run(*x, 2)", CallShape(1, has_star=True)),
        ("run", "run(1, **x)", CallShape(1, has_double_star=True)),
        ("run", "run(run)", CallShape(1)),
        ("kept", "kept(1)", CallShape(1)),
        # Who knows what the decorator does with it.
        ("changed", "changed(1)", None),
        ("Service", "Service(1)", CallShape(1)),
        ("Service.__init__", "Service(1)", CallShape(1)),
        ("Remade.__init__", "Remade(1)", None),
        ("Service.go", "Service(1).go(2)", CallShape(1)),
        # The object is given too, but is no parameter.
        ("Service.go", "Service.go(Service(1), 2)", CallShape(1)),
        ("Service.go", "Service.go(*x)", CallShape(0, has_star=True)),
        ("Service.go", "Service.go()", None),
        ("Service.make", "Service.make(2)", CallShape(1)),
        ("Service.plain", "Service.plain(2)", CallShape(1)),
        # Two calls on one line.
        ("run", "run(1); run(2)", CallShape(1)),
        ("run", "run(1); run(1, 2)", None),
        ("run", "run(1, 2); run(1, 2); run(1)", None),
        ("run", "run(1); run(1, 2); run(1)", None),
    ],
)
def test_the_shape_of_a_call(
    name: str,
    code: str,
    shape: CallShape | None,
) -> None:
    assert shapes(name, code) == [shape]


def test_calls_of_a_base_constructor() -> None:
    snapshot = build_snapshot({"a.py": SERVICE}, Readings())

    assert [
        use.call for use in snapshot.uses_of(("a.py", "Service.__init__"))
    ] == [CallShape(1), CallShape(1)]


def test_a_use_through_an_override_keeps_the_shape() -> None:
    snapshot = build_snapshot(
        {
            "a.py": (
                "class A:\n    def go(self, a): ...\n"
                "class B(A):\n    def go(self, a): ...\n"
                "def f(a: A): a.go(1)\n"
            ),
        },
        Readings(),
    )
    [use] = snapshot.uses_of(("a.py", "B.go"))

    assert (use.through, use.call) == ("A", CallShape(1))


def test_the_shape_does_not_tell_uses_apart() -> None:
    snapshot = build_snapshot({"a.py": "def f(): ...\nf()\n"}, Readings())
    [use] = snapshot.uses_of(("a.py", "f"))

    assert use == type(use)(use.target, "a.py", 2, 2, "", "call")
