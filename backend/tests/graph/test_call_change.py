"""Tests for how a new signature breaks the calls of the old one."""

import pytest

from app.graph.call_change import call_change, change_for_callers
from app.graph.impact import call_change as from_impact
from app.graph.python_reader import read_python
from app.graph.syntax import Parameter
from app.graph.typescript_reader import read_typescript

ORDER = "takes its arguments in a different order"


def python(parameters: str) -> tuple[Parameter, ...]:
    [item] = read_python("a.py", f"def f({parameters}): ...").definitions

    return item.parameters or ()


def typescript(parameters: str) -> tuple[Parameter, ...]:
    [item] = read_typescript(
        "a.ts",
        f"function f({parameters}) {{}}",
    ).definitions

    return item.parameters or ()


@pytest.mark.parametrize(
    ("old", "new", "change"),
    [
        ("a", "a", None),
        ("a", "a, b=1", None),
        ("a", "a, *, b=1, **rest", None),
        ("a", "a, b", 'now requires "b"'),
        ("a", "a, *, b", 'now requires "b"'),
        ("a=1", "a", 'now requires "a"'),
        ("a, b", "a", 'no longer takes "b"'),
        ("a, b", "a, c", '"b" is now called "c"'),
        ("a, *, b=1", "a, *, c=1", '"b" is now called "c"'),
        # Not a new name only: it was not required before.
        ("a, b=1", "a, c", 'now requires "c"'),
        # Two new names: nothing says which one is which.
        ("a=1, b=1", "c=1, d=1", 'no longer takes "a"'),
        ("a, b", "b, a", ORDER),
        ("a, b=1", "a, c=1, b=1", ORDER),
        # The second value given goes somewhere else now.
        ("a, *rest", "a, b=1, *rest", ORDER),
        ("a, b", "a, *, b", '"b" must now be named'),
        ("a, *, b", "a, b", None),
        ("a, *rest", "a", 'no longer takes "*rest"'),
        ("a, **rest", "a", 'no longer takes "**rest"'),
        ("*a, **b", "*c, **d", None),
        # All that was given before is still taken.
        ("a, b=1", "*args, **kwargs", None),
        ("a, *, b=1", "a, **rest", None),
        ("a, b=1", "a, **rest", 'no longer takes "b"'),
        # The first rule that applies wins.
        ("a, b, c", "c, b, d, e", 'now requires "d"'),
    ],
)
def test_call_change(old: str, new: str, change: str | None) -> None:
    assert call_change(python(old), python(new)) == change


def test_impact_offers_it_too() -> None:
    assert from_impact is call_change


@pytest.mark.parametrize(
    ("old", "new", "change"),
    [
        ("a: A, b: B", "a: A, c: B", None),
        ("{ a, b }: Props", "props: Props", None),
        ("a: A, b?: B", "a: A, c: B", 'now requires "c"'),
        ("a: A", "a: A, b: B", 'now requires "b"'),
        ("a: A, b: B", "a: A", 'no longer takes "b"'),
        ("a: A, b: B", "b: B, a: A", ORDER),
        ("a: A, b: B", "...all: A[]", None),
        ("...all: A[]", "a?: A", 'no longer takes "...all"'),
    ],
)
def test_names_mean_nothing_to_a_typescript_caller(
    old: str,
    new: str,
    change: str | None,
) -> None:
    assert (
        change_for_callers(typescript(old), typescript(new), "typescript")
        == change
    )
