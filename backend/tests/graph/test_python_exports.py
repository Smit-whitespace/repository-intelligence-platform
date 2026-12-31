"""Tests for the names a Python file says it exports."""

import ast
import time
import tracemalloc

import pytest

from app.graph.python_exports import Exported, exported_names


def exported(text: str) -> Exported | None:
    return exported_names(ast.parse(text))


@pytest.mark.parametrize(
    "change",
    [
        "__all__ += __all__",
        "__all__.extend(__all__)",
        "__all__ = __all__ + __all__",
        '__all__ += ["a"] + __all__',
        "__all__ = __all__ + (__all__ + __all__)",
    ],
)
def test_a_list_added_to_itself_takes_no_memory(change: str) -> None:
    # Few enough that a list that does grow cannot fill the memory.
    tree = ast.parse('__all__ = ["a", "b"]\n' + f"{change}\n" * 14)
    tracemalloc.start()

    try:
        started = time.perf_counter()
        found = exported_names(tree)
        seconds = time.perf_counter() - started
        _, peak = tracemalloc.get_traced_memory()

    finally:
        tracemalloc.stop()

    assert found == Exported(frozenset({"a", "b"}), is_complete=False)
    assert peak < 100_000
    assert seconds < 2


@pytest.mark.parametrize(
    "change",
    [
        '__all__.append("{}")',
        '__all__ += ["{}"]',
        '__all__ = __all__ + ["{}"]',
        '__all__ = ["{}"] + __all__',
    ],
)
def test_many_small_changes_take_little_time(change: str) -> None:
    count = 40_000
    lines = [change.format(f"name{number}") for number in range(count)]
    tree = ast.parse("\n".join(["__all__ = []", *lines]))

    started = time.perf_counter()
    found = exported_names(tree)
    seconds = time.perf_counter() - started

    assert found is not None
    assert found.is_complete
    assert len(found.names) == count
    assert seconds < 3


def test_a_name_written_twice_is_there_until_both_are_removed() -> None:
    start = '__all__ = ["a", "b"]\n__all__ += ["a"]\n'
    remove = '__all__.remove("a")\n'

    assert exported(start + remove) == Exported(frozenset({"a", "b"}), True)
    assert exported(start + remove * 2) == Exported(frozenset({"b"}), True)


@pytest.mark.parametrize(
    "statement",
    [
        "with x as __all__: ...",
        "with x as (y, __all__): ...",
        "for __all__ in x: ...",
        "async def f():\n    global __all__\n    async for __all__ in x: ...",
        "match x:\n    case __all__: ...",
        "match x:\n    case [*__all__]: ...",
        "match x:\n    case {'k': 1, **__all__}: ...",
        "match x:\n    case int() as __all__: ...",
        "try: ...\nexcept E as __all__: ...",
        "(__all__ := x)",
        "y, __all__ = x",
        "[*__all__] = x",
        "import x as __all__",
        "import __all__.x",
        "from x import __all__",
        "from x import y as __all__",
        "del __all__",
        "del (x, __all__)",
        "def __all__(): ...",
        "class __all__: ...",
        "type __all__ = int",
    ],
)
def test_any_other_way_to_bind_all_makes_it_unsure(statement: str) -> None:
    unsure = Exported(frozenset(), is_complete=False)

    assert exported(f'__all__ = ["a"]\n{statement}') == unsure
    assert exported(statement) == unsure


@pytest.mark.parametrize(
    "statement",
    [
        "if x:\n    __all__: list[str]",
        "print(__all__)",
        "import x.__all__",
        "x.__all__ = []",
        "match x:\n    case y.__all__: ...",
    ],
)
def test_what_does_not_bind_all_leaves_it_known(statement: str) -> None:
    known = Exported(frozenset({"a"}), is_complete=True)

    assert exported(f'__all__ = ["a"]\n{statement}') == known
    assert exported(statement) is None
