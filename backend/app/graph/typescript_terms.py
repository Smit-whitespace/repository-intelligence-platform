"""What one TypeScript or JavaScript file says about its names.

A ``Term`` is a name as far as its own file explains it: "the member
``get`` of what ``./api`` exports as ``api``". ``typescript_uses`` works
out which definition that is. Standard library only.
"""

from collections.abc import Collection, Mapping
from dataclasses import dataclass

from app.graph.syntax import FileSyntax
from app.graph.typescript_scopes import EVERY, Space
from app.graph.uses import CallShape, UseKind


@dataclass(frozen=True, slots=True)
class Own:
    """A definition at the top level of the file."""

    name: str


@dataclass(frozen=True, slots=True)
class Imported:
    """What a module exports under a name; None for the module itself."""

    module: str
    name: str | None


@dataclass(frozen=True, slots=True)
class InstanceOf:
    """A value of a class, by a stated type or ``new``."""

    of: "Term"
    # Built with ``new``, so it belongs to no class below this one.
    is_exact: bool = False
    # A stated type names a type, ``new`` and ``this`` a value.
    named_as: Space = "type"


@dataclass(frozen=True, slots=True)
class Above:
    """``super`` in a class of the file."""

    class_name: str
    is_static: bool


@dataclass(frozen=True, slots=True)
class Term:
    start: Own | Imported | InstanceOf | Above
    members: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class Site:
    """A place where a term is used."""

    term: Term
    line: int
    end_line: int
    inside: str
    kind: UseKind
    # ``new X()``, which also calls the constructor.
    builds: bool = False
    # It only uses a definition that is one of these.
    spaces: Collection[Space] = EVERY
    # What a call gives; None for a JSX element or a tagged template.
    call: CallShape | None = None


@dataclass(frozen=True, slots=True)
class Member:
    """A method or field of a class."""

    is_method: bool
    # What a field holds, if its type is stated or it is built there.
    holds: InstanceOf | None = None


@dataclass(frozen=True, slots=True)
class ClassFacts:
    """A class at the top level of a file."""

    base: Term | None
    # Also when it is not known which one.
    has_base: bool
    # By name, and whether the member is static.
    members: Mapping[tuple[str, bool], Member]


@dataclass(frozen=True, slots=True)
class TypeScriptFile:
    """All that is kept of one file. Shared, so never changed."""

    syntax: FileSyntax
    sites: tuple[Site, ...]
    # Exported name -> what it is. ``export *`` is in ``stars``.
    exports: Mapping[str, Term]
    stars: tuple[str, ...]
    classes: Mapping[str, ClassFacts]
    # Top-level variables that hold an object of a class, and those of
    # them that always hold the same one.
    values: Mapping[str, InstanceOf]
    constants: frozenset[str]
    # What the top-level definitions are; one that is left out may be
    # anything.
    spaces: Mapping[str, Collection[Space]]
    # Members of objects that a later ``...x`` may replace.
    replaced: frozenset[str]
