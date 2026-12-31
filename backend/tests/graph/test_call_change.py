"""Tests for how a new signature breaks the calls of the old one."""

import time

import pytest

from app.graph.call_change import call_change, call_fits, change_for_callers
from app.graph.impact import call_change as from_impact
from app.graph.python_reader import read_python
from app.graph.syntax import Parameter
from app.graph.typescript_reader import read_typescript
from app.graph.uses import CallShape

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
        ("**a: str", "**b: Options", 'no longer takes "**a"'),
        ("**a: str", "**b: str", None),
        ("**a: str", "**a: Options", None),
        ("**a", "**b: Options", None),
        # All that was given before is still taken.
        ("a, b=1", "*args, **kwargs", None),
        ("a, *, b=1", "a, **rest", None),
        ("a, b=1", "a, **rest", 'no longer takes "b"'),
        # The old name is still taken, by **rest.
        ("a, *, b=1, **rest", "a, *, c=1, **rest", None),
        ("a, *, b, **rest", "a, *, c, **rest", 'now requires "c"'),
        ("a, b=1, **rest", "a, c=1, **rest", '"b" is now called "c"'),
        ("a, b", "a, /, b", '"a" can no longer be named'),
        ("a, b, /", "c, d, /", None),
        ("a, /, b", "c, /, b, d", 'now requires "d"'),
        ("a, /", "a", None),
        ("a, b, /", "b, a, /", ORDER),
        # The first rule that applies wins.
        ("a, b, c", "c, b, d, e", 'now requires "d"'),
    ],
)
def test_call_change(old: str, new: str, change: str | None) -> None:
    assert call_change(python(old), python(new)) == change


REPLACED = 'now requires "b"'
RENAMED = '"a" is now called "b"'


@pytest.mark.parametrize(
    ("old", "new", "change", "fits"),
    [
        ("a: str", "b: Options", REPLACED, False),
        ("a: str", "b: str", RENAMED, True),
        ('a: "Options"', "b: Options", RENAMED, True),
        ("a: Optional[str]", "b: str | None", RENAMED, True),
        ("a: str", "b: str | None", REPLACED, False),
        # Nobody says that the type is another one.
        ("a", "b: Options", RENAMED, True),
        ("a: str", "b", RENAMED, True),
        ("a='x'", "b=1", RENAMED, True),
        # Neither has to be given.
        ("a: str = ''", "b: int = 1", 'no longer takes "a"', False),
        ("a: str, /", "b: Options, /", REPLACED, False),
        ("a: str, /", "b: str, /", None, True),
        ("*a: str", "*b: Options", 'no longer takes "*a"', False),
        ("*a: str", "*b: str", None, True),
        # The type alone is not looked at.
        ("a: str", "a: Options", None, True),
        ("a: str, /", "a: Options, /", None, True),
        ("*a: str", "*a: Options", None, True),
    ],
)
def test_a_new_name_with_another_type_is_another_parameter(
    old: str,
    new: str,
    change: str | None,
    fits: bool,
) -> None:
    before, after = python(old), python(new)

    assert call_change(before, after) == change
    assert call_fits(CallShape(1), before, after) is fits


def test_a_rest_with_another_type_leaves_other_calls_alone() -> None:
    before, after = python("x, *a: str"), python("x, *b: Options")

    assert call_fits(CallShape(1), before, after)
    assert not call_fits(CallShape(2), before, after)


GONE = 'no longer takes "a"'


@pytest.mark.parametrize(
    ("old", "new", "change", "call", "fits"),
    [
        # ``*r`` and ``**k`` take the old name, not the value in its place.
        ("a: str = '', *r, **k", "b: Options = 0, *r, **k", GONE, "1", False),
        ("a: str = '', *r, **k", "b: Options = 0, *r, **k", GONE, "0", True),
        ("a: str = '', *r, **k", "b: Options = 0, *r, **k", GONE, "a", False),
        (
            "a: str = '', /, *r, **k",
            "b: Options = 0, /, *r, **k",
            GONE,
            "1",
            False,
        ),
        ("a: str = '', *r, **k", "b: str = '', *r, **k", None, "1", False),
        ("a='', *r, **k", "b: Options = 0, *r, **k", None, "1", False),
        # Into another parameter than before, for which it was not meant.
        ("a: str = ''", "*r: int, **k: int", GONE, "1", False),
        ("*, a: str = ''", "**k: int", GONE, "a", False),
        ("*, a: str = ''", "**k: int", GONE, "0", True),
        ("**k: str", "*, a: int = 1, **k: str", 'now takes "a" itself', "a", False),
        ("**k: str", "*, a: int = 1, **k: str", 'now takes "a" itself', "x", True),
        # These say that they take anything.
        ("a: str = ''", "*r: Any, **k: typing.Any", None, "1", False),
        ("**k: Any", "*, a: int = 1, **k: Any", None, "a", False),
        ("a: str = ''", "*r: object, **k: object", None, "1", False),
        ("*, a: str = ''", "**k: object", None, "a", False),
        # In the same place it is a type like any other.
        ("a: str = ''", "b: object = 0", GONE, "1", False),
        ("**k: str", "**w: object", 'no longer takes "**k"', "x", False),
        # The same name, but not the same parameter.
        (
            "**k: str",
            "*, k: int = 1, **w: str",
            'no longer takes "**k"',
            "k",
            False,
        ),
        ("*, k: int = 1", "**k: str", 'no longer takes "k"', "k", False),
        ("k: int = 1", "*, k: str = ''", '"k" must now be named', "k", True),
        # All that ``**k`` takes.
        ("**a: str", "**b: Options", 'no longer takes "**a"', "x", False),
        ("**a: str", "**b: Options", 'no longer takes "**a"', "0", True),
        ("x, **a: str", "x, **b: Options", 'no longer takes "**a"', "1", True),
    ],
)
def test_a_value_that_goes_to_another_parameter(
    old: str,
    new: str,
    change: str | None,
    call: str,
    fits: bool,
) -> None:
    """``call`` is the number of values, or the name of the only one."""

    before, after = python(old), python(new)
    shape = (
        CallShape(int(call))
        if call.isdigit()
        else CallShape(0, frozenset({call}))
    )

    assert call_change(before, after) == change
    assert call_fits(shape, before, after) is fits


def test_many_parameters_take_no_time() -> None:
    before = python(", ".join(f"a{n}: str = ''" for n in range(3000)))
    after = (*before, *python("*r: str, **k: str"))
    shape = CallShape(1000, frozenset({"a2000", "a2500"}))
    start = time.perf_counter()

    assert call_change(before, after) is None
    assert call_fits(shape, before, after)
    assert time.perf_counter() - start < 0.5


def test_a_call_of_an_override_with_types_in_its_own_words() -> None:
    before, after = python("a: str, /"), python("b: Options, /")

    assert call_fits(CallShape(1), before, after, is_override=True)
    assert not call_fits(CallShape(1), before, after)

    before, after = python("**a: str"), python("**b: Options")
    shape = CallShape(0, frozenset({"x"}))

    assert call_fits(shape, before, after, is_override=True)


@pytest.mark.parametrize(
    ("old", "new", "change"),
    [
        ("a: str", "b: Options", RENAMED),
        ("a: str, /", "b: Options, /", None),
        ("*a: str", "*b: Options", None),
        ("**a: str", "**b: Options", None),
        ("a: str = '', *r, **k", "b: Options = 0, *r, **k", None),
    ],
)
def test_a_python_override_may_state_types_in_its_own_words(
    old: str,
    new: str,
    change: str | None,
) -> None:
    before, after = python(old), python(new)

    assert (
        change_for_callers(before, after, "python", is_override=True) == change
    )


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


@pytest.mark.parametrize(
    ("old", "new", "positional", "keywords", "fits"),
    [
        # A required one is given, or not.
        ("a", "a, b", 1, "", False),
        ("a", "a, b", 2, "", True),
        ("a", "a, b", 1, "b", True),
        ("a, b=1", "a, b", 1, "", False),
        ("a, b=1", "a, b", 1, "b", True),
        # A dropped one.
        ("a, b=1", "a", 1, "", True),
        ("a, b=1", "a", 2, "", False),
        ("a, b=1", "a", 1, "b", False),
        ("a, *rest", "a", 1, "", True),
        ("a, *rest", "a", 3, "", False),
        ("a, **rest", "a", 1, "", True),
        ("a, **rest", "a", 1, "c", False),
        # Another name.
        ("a, b", "a, c", 2, "", True),
        ("a, b", "a, c", 1, "b", False),
        ("a, b", "a, c", 1, "c", True),
        # Another one in its place: nothing says that it means the same.
        ("a, b", "a, c, d=1, *, e=1", 2, "", False),
        ("a, b=1", "a, c", 2, "", False),
        ("a, b", "c, d", 2, "", False),
        ("a, b", "a, c, d=1, *, e=1", 1, "c", True),
        # Nobody could name these.
        ("a, b, /", "c, d, /, *, e=1", 2, "", True),
        # Another order.
        ("a, b", "b, a", 0, "a b", True),
        ("a, b", "b, a", 1, "b", False),
        ("a, b", "b, a", 2, "", False),
        ("a, b=1", "a, c=1, b=1", 1, "b", True),
        ("a, b=1", "a, c=1, b=1", 2, "", False),
        ("a, *rest", "a, b=1, *rest", 1, "", True),
        ("a, *rest", "a, b=1, *rest", 2, "", False),
        # By name only, or never by name.
        ("a, b", "a, *, b", 1, "b", True),
        ("a, b", "a, *, b", 2, "", False),
        ("a, b", "a, /, b", 1, "b", True),
        ("a, b", "a, /, b", 0, "a b", False),
    ],
)
def test_a_call_that_means_the_same(
    old: str,
    new: str,
    positional: int,
    keywords: str,
    fits: bool,
) -> None:
    shape = CallShape(positional, frozenset(keywords.split()))

    assert call_fits(shape, python(old), python(new)) is fits


@pytest.mark.parametrize(
    "shape",
    [
        None,
        CallShape(2, has_star=True),
        CallShape(2, has_double_star=True),
    ],
)
def test_a_call_that_hides_something_is_never_sure(
    shape: CallShape | None,
) -> None:
    assert not call_fits(shape, python("a"), python("a, b"))
