"""What the names in one Python file can stand for.

An expression is kept as a small ``Term`` instead of the tree itself,
which would take many times the memory. ``None`` in place of a term
means that nothing useful is known. Standard library only.
"""

from dataclasses import dataclass, field
from typing import Literal

from app.graph.python_exports import Exported
from app.graph.syntax import FileSyntax, ImportRef
from app.graph.uses import CallShape, DefinitionKey, UseKind

How = Literal["item", "slice", "element", "entered", "raised", "values"]


@dataclass(eq=False, slots=True)
class Variable:
    """A name in one scope, with everything that is ever put in it."""

    name: str
    # File and qualified name, for a name of the module or of a class.
    key: DefinitionKey | None = None
    values: list["Term | None"] = field(default_factory=list)


@dataclass(eq=False, slots=True)
class Unbound:
    """A name the file does not bind: a builtin, or from ``import *``."""

    path: str
    name: str


@dataclass(eq=False, slots=True)
class Imported:
    path: str
    ref: ImportRef


@dataclass(eq=False, slots=True)
class Dotted:
    """A dotted name in a string: ``patch("app.chat.service.X")``."""

    path: str
    name: str


@dataclass(eq=False, slots=True)
class Member:
    """``owner.name``"""

    owner: "Term"
    name: str
    # The class this is written in, for a ``__name`` of that class only.
    private_to: "ClassFacts | None" = None


@dataclass(eq=False, slots=True)
class Call:
    function: "Term"
    arguments: tuple["Term | None", ...]


@dataclass(eq=False, slots=True)
class Part:
    """Something taken out of ``whole``; ``index`` if it is a fixed one."""

    whole: "Term"
    how: How
    index: int | None = None


@dataclass(eq=False, slots=True)
class Either:
    """``a or b``, ``a if x else b``; in an annotation ``A | B``."""

    choices: tuple["Term | None", ...]


@dataclass(eq=False, slots=True)
class Display:
    """A list, tuple or dict written out, or made by a comprehension."""

    kind: Literal["list", "tuple", "dict"]
    items: tuple["Term | None", ...]


@dataclass(eq=False, slots=True)
class Applied:
    """``base[arguments]`` in an annotation."""

    base: "Term"
    arguments: tuple["Term | None", ...]
    # ``T`` of ``Callable[[T], T]``, which gives back what it is given.
    passes_on: "Term | None" = None


@dataclass(eq=False, slots=True)
class Stated:
    """A value whose type is written down."""

    annotation: "Term | None"


@dataclass(eq=False, slots=True)
class Receiver:
    """``self`` or ``cls``."""

    owner: "ClassFacts"
    is_class: bool


@dataclass(eq=False, slots=True)
class Super:
    owner: "ClassFacts"


@dataclass(eq=False, slots=True)
class Fixture:
    """The test fixture that a parameter of this name receives."""

    path: str
    name: str
    owners: tuple["ClassFacts", ...]
    asked_by: "FunctionFacts | None" = None


@dataclass(eq=False, slots=True)
class Nothing:
    """``None``"""


@dataclass(eq=False, slots=True)
class FunctionFacts:
    path: str
    qualified_name: str
    line: int
    # More than one if the function is overloaded.
    returns: list["Term | None"] = field(default_factory=list)
    # From the top down, without the ``@x.setter`` of a property.
    decorators: tuple["Term | None", ...] = ()
    # ``T`` of ``def f(x: T) -> T``, which gives back what it is given.
    passes_on: "Term | None" = None
    is_property: bool = False
    # A cached_property: an attribute of the object can take its place.
    is_cached: bool = False
    is_context_manager: bool = False
    is_overload: bool = False
    # The name tests ask for, if this is a fixture.
    fixture_name: str | None = None


@dataclass(eq=False, slots=True)
class ClassFacts:
    path: str
    qualified_name: str
    line: int
    bases: tuple["Term | None", ...] = ()
    # Names of the class body, and those assigned to ``self``.
    members: dict[str, Variable] = field(default_factory=dict)
    # A dataclass: Python writes its __init__.
    has_made_init: bool = False
    # A decorator or metaclass may have added to it or changed it.
    is_remade: bool = False
    # What is given as its ``metaclass``: at most one.
    metaclasses: tuple["Term | None", ...] = ()


Term = (
    Variable
    | Unbound
    | Imported
    | Dotted
    | Member
    | Call
    | Part
    | Either
    | Display
    | Applied
    | Stated
    | Receiver
    | Super
    | Fixture
    | Nothing
    | FunctionFacts
    | ClassFacts
)


@dataclass(eq=False, slots=True)
class Site:
    """A place where a term is written."""

    term: Term
    line: int
    end_line: int
    inside: str
    kind: UseKind
    call: CallShape | None = None


@dataclass(frozen=True)
class PythonFile:
    """Everything one file's text says about names."""

    syntax: FileSyntax
    names: dict[str, Variable]  # of the module
    star_imports: tuple[ImportRef, ...]
    # None if there is no ``__all__``.
    exported: Exported | None
    classes: tuple[ClassFacts, ...]
    sites: tuple[Site, ...]


def part_of(
    whole: Term | None,
    how: How,
    index: int | None = None,
) -> Term | None:
    return None if whole is None else Part(whole, how, index)


def is_private(
    name: str,
) -> bool:
    """``__name``, which Python keeps for the class it is written in."""

    return name.startswith("__") and not name.endswith("__")
