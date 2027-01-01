"""What a Python expression can turn out to be, across files.

``None`` in place of a value means unknown. Standard library only.
"""

from collections.abc import Iterable, Sequence
from dataclasses import dataclass

from app.graph.python_terms import ClassFacts, FunctionFacts
from app.graph.uses import DefinitionKey


@dataclass(frozen=True, slots=True)
class Module:
    location: str
    """The path without ``.py`` or ``/__init__.py``."""


@dataclass(frozen=True, slots=True)
class Instance:
    of: ClassFacts
    # True for an object just made by its class. Any other object may
    # belong to a class below it.
    exact: bool = False


@dataclass(frozen=True, slots=True)
class ClassObject:
    of: ClassFacts
    # False for ``cls`` and ``type[X]``, which may be a class below it.
    exact: bool = True
    # Reached by its own name. What a field, list or dict holds may have
    # been replaced, in a class below as well, so calling that may give
    # an object of a class below this one.
    by_name: bool = True


@dataclass(frozen=True, slots=True)
class Bases:
    """``super()`` in a method of this class."""

    of: ClassFacts


@dataclass(frozen=True, slots=True)
class Function:
    facts: FunctionFacts
    receiver: ClassFacts | None = None


@dataclass(frozen=True, slots=True)
class Several:
    item: "Value | None"


@dataclass(frozen=True, slots=True)
class Fixed:
    """A tuple of known length."""

    items: tuple["Value | None", ...]


@dataclass(frozen=True, slots=True)
class Keyed:
    key: "Value | None"
    item: "Value | None"


@dataclass(frozen=True, slots=True)
class Context:
    """What ``with`` gives is ``entered``."""

    entered: "Value | None"


@dataclass(frozen=True, slots=True)
class Maker:
    """A value whose type is ``Callable[..., result]``."""

    result: "Value | None"
    # Gives back what it is given, as many decorators do.
    passes_on: bool = False


@dataclass(frozen=True, slots=True)
class Special:
    name: str

Value = (
    Module
    | Instance
    | ClassObject
    | Bases
    | Function
    | Several
    | Fixed
    | Keyed
    | Context
    | Maker
    | Special
)

NONE = Special("None")

SELF = Special("Self")

CONTAINERS = (Several, Fixed, Keyed)


@dataclass(frozen=True, slots=True)
class Meaning:
    value: Value | None = None
    # The definition the expression names, if it names one.
    target: DefinitionKey | None = None
    # For a method: the class that has it, and the class it was asked of
    # if the object may belong to a class below that one.
    owner: ClassFacts | None = None
    asked_of: ClassFacts | None = None


UNKNOWN = Meaning()

# A distinct object: the value depends on itself (``x = x.parent``).
CIRCULAR = Meaning()

# Another one: an ``import *`` may have brought this name, or not.
UNSURE = Meaning()


def merged(
    one: Value | None,
    other: Value | None,
) -> Value | None:
    """The type of a value that is one or the other; None if unsure.

    ``None`` as a value of the program does not count: ``X | None`` is X.
    """

    if one is NONE or one == other:
        return other

    if other is NONE:
        return one

    # An exact and an ordinary X are an ordinary X.
    one, other = loosened(one), loosened(other)

    if one == other:
        return one

    if isinstance(one, Several) and isinstance(other, Several):
        return Several(merged(one.item, other.item))

    if isinstance(one, Keyed) and isinstance(other, Keyed):
        return Keyed(
            merged(one.key, other.key),
            merged(one.item, other.item),
        )

    return None


def loosened(
    value: Value | None,
) -> Value | None:
    """The same type, but its objects may belong to classes below it."""

    if isinstance(value, Instance):
        return Instance(value.of)

    if isinstance(value, ClassObject):
        return ClassObject(value.of, value.exact, by_name=False)

    if isinstance(value, Several):
        return Several(loosened(value.item))

    if isinstance(value, Fixed):
        return Fixed(tuple(map(loosened, value.items)))

    if isinstance(value, Keyed):
        return Keyed(loosened(value.key), loosened(value.item))

    return value


def all_merged(
    values: Iterable[Value | None],
) -> Value | None:
    result: Value | None = NONE

    for value in values:
        result = merged(result, value)

    return result


def with_self(
    value: Value | None,
    receiver: ClassFacts,
) -> Value | None:
    """Put the class in the place of ``Self``."""

    if value is SELF:
        return Instance(receiver)

    if isinstance(value, Several):
        return Several(with_self(value.item, receiver))

    if isinstance(value, Context):
        return Context(with_self(value.entered, receiver))

    return value


def container_method(
    owner: Value | None,
    name: str,
    arguments: Sequence[Value | None],
) -> Value | None:
    """What a method of a list or dict gives."""

    if isinstance(owner, Keyed):
        if name in {"get", "pop", "setdefault"}:
            # The second argument is given if the key is not there.
            return all_merged([owner.item, *arguments[1:]])

        if name == "values":
            return Several(owner.item)

        if name == "keys":
            return Several(owner.key)

        if name == "items":
            return Several(Fixed((owner.key, owner.item)))

    if isinstance(owner, Several) and name in {"pop", "popleft"}:
        return owner.item

    return owner if name == "copy" and isinstance(owner, CONTAINERS) else None
