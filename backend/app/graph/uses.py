"""What it means to use a definition, for every language.

Standard library only: the commit hook's ``--impact`` loads this file.
"""

import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import PurePosixPath
from typing import Generic, Literal, Protocol, TypeVar

from app.graph.resolver import Resolver
from app.graph.syntax import FileSyntax

DefinitionKey = tuple[str, str]
"""A definition's file and its qualified name."""

UseKind = Literal["call", "name", "import", "base", "type", "test"]


@dataclass(frozen=True, slots=True)
class CallShape:
    """What a call gives, without the values."""

    positional: int  # those written out, and not ``self``
    keywords: frozenset[str] = frozenset()
    # ``*values`` or ``**values``, which hide how many or which there are.
    has_star: bool = False
    has_double_star: bool = False
    # ``<Component a={1} />``, which always gives one object.
    is_element: bool = False


@dataclass(frozen=True, slots=True)
class Use:
    """A place where a definition is used."""

    target: DefinitionKey
    path: str
    line: int
    end_line: int  # of the whole call for a call, else the line
    inside: str  # the definition around it, "" at top level
    kind: UseKind
    # The base class, when only an override or its base is named here.
    through: str | None = None
    # For a call, if it is sure what the definition is given. Two calls
    # on the same lines are one use, with a shape if they share it.
    call: CallShape | None = field(default=None, compare=False)


class Reading(Protocol):
    """What a language keeps of one file: at least its syntax."""

    @property
    def syntax(self) -> FileSyntax: ...


ReadingT = TypeVar("ReadingT", bound=Reading)


@dataclass(frozen=True)
class FoundUses:
    """Every use in the files of one language."""

    # Each place once, for the definition it names. Never ``through``:
    # ``Overrides`` works those out from the three fields below.
    uses: list[Use] = field(default_factory=list)
    # For the use of a method that can be an override: the classes it was
    # asked of, if the object may belong to a class below them.
    asked_of: dict[Use, tuple[DefinitionKey, ...]] = field(
        default_factory=dict,
    )
    # A class -> the classes it names as its bases.
    bases: dict[DefinitionKey, list[DefinitionKey]] = field(
        default_factory=dict,
    )
    # The methods that can override another or be overridden.
    methods: set[DefinitionKey] = field(default_factory=set)
    # Files that could not be followed to the end; the rest is kept.
    partly_read: set[str] = field(default_factory=set)
    # Files the time ran out for.
    not_reached: set[str] = field(default_factory=set)


@dataclass(frozen=True)
class Language(Generic[ReadingT]):
    """How the uses in one language are found, in two steps.

    ``read`` does all the work that one file's text decides. Its result
    is kept as long as the text stays the same, and is shared between
    threads, so nothing may change it afterwards. ``find_uses`` joins the
    readings of a whole project; the float is a ``time.monotonic()``
    after which it stops.
    """

    suffixes: tuple[str, ...]
    read: Callable[[str, str], ReadingT]  # path, text; may raise Unreadable
    find_uses: Callable[
        [Mapping[str, ReadingT], Resolver, float | None],
        FoundUses,
    ]


def is_past(
    deadline: float | None,
) -> bool:
    """``deadline`` is a ``time.monotonic()``; None never comes."""

    return deadline is not None and time.monotonic() > deadline


def is_test_path(
    path: str,
) -> bool:
    """Whether a file holds tests or what tests need, by its path."""

    parts = PurePosixPath(path.lower())
    name = parts.name

    return (
        not {"tests", "test", "__tests__"}.isdisjoint(parts.parts[:-1])
        or name == "conftest.py"
        or name.startswith("test_")
        or name.endswith("_test.py")
        or ".test." in name
        or ".spec." in name
    )
