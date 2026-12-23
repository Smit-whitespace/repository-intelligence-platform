"""Which variable a name in a Python file means, by Python's own rules.

``Scopes`` knows the functions and classes around the place being read;
the classes that build on it read the code. Standard library only.
"""

import ast
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Literal

from app.graph.python_nodes import bound_names
from app.graph.python_terms import ClassFacts, Site, Term, Unbound, Variable
from app.graph.uses import UseKind


@dataclass(eq=False, slots=True)
class Scope:
    names: dict[str, Variable] = field(default_factory=dict)
    is_class: bool = False
    # Names of a class body that only a ``def`` binds: never a type.
    methods: frozenset[str] = frozenset()
    # Holds only ``T`` of ``class A[T]`` or ``def f[T]``.
    is_types: bool = False


@dataclass(frozen=True, slots=True)
class Place:
    """What encloses the code being read."""

    # The definition a use here counts for.
    inside: str = ""
    # Like ``inside``, but also names what is within a function.
    prefix: str = ""
    in_function: bool = False
    # The classes around this place, the nearest first.
    owners: tuple[ClassFacts, ...] = ()
    # Parameters that a pytest mark around this place fills.
    given: frozenset[str] = frozenset()


class Scopes:
    """The scopes around one place in a file."""

    def __init__(
        self,
        path: str,
    ) -> None:
        self.path = path
        self.module = Scope()
        self.sites: list[Site] = []

        self._scopes = [self.module]
        self._place = Place()

    def _open(
        self,
        scope: Scope,
        body: Sequence[ast.AST],
    ) -> None:
        """Make the variables of everything that ``body`` binds."""

        for name, declared in bound_names(body):
            if declared is None:
                scope.names.setdefault(name, Variable(name))

            else:
                scope.names[name] = self._outer_variable(name, declared)

    def _outer_variable(
        self,
        name: str,
        declared: Literal["global", "nonlocal"],
    ) -> Variable:
        if declared == "nonlocal":
            for scope in reversed(self._scopes):
                if not scope.is_class and name in scope.names:
                    return scope.names[name]

        return self.module.names.setdefault(
            name,
            Variable(name, key=(self.path, name)),
        )

    def _look_up(
        self,
        name: str,
        *,
        as_type: bool = False,
    ) -> Variable | Unbound:
        # The scope of ``[T]`` hides nothing of the class around it.
        innermost = next(
            scope for scope in reversed(self._scopes) if not scope.is_types
        )

        for scope in reversed(self._scopes):
            # A class body's names are not visible inside its methods.
            if name in scope.names and (
                not scope.is_class
                or (
                    scope is innermost
                    and not (as_type and name in scope.methods)
                )
            ):
                return scope.names[name]

        return Unbound(self.path, name)

    def _put(
        self,
        name: str,
        term: Term | None,
    ) -> None:
        """Note that ``term`` is put in a variable of this scope."""

        for scope in reversed(self._scopes):
            if name in scope.names:
                scope.names[name].values.append(term)

                return

    def _use(
        self,
        term: Term,
        line: int,
        kind: UseKind,
        end_line: int | None = None,
    ) -> None:
        self.sites.append(
            Site(
                term,
                line,
                line if end_line is None else end_line,
                self._place.inside,
                kind,
            ),
        )

    def _enter(
        self,
        name: str,
        *,
        owner: ClassFacts | None = None,
    ) -> Place:
        """Go into a definition; returns the place to go back to."""

        before = self._place
        nested = f"{before.prefix}{name}"
        self._place = Place(
            # Definitions inside a function are not listed on their own.
            inside=before.inside if before.in_function else nested,
            prefix=f"{nested}.",
            in_function=before.in_function or owner is None,
            owners=(owner, *before.owners) if owner else before.owners,
            given=before.given,
        )

        return before
