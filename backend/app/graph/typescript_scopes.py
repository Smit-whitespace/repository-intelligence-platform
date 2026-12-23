"""Which names a piece of TypeScript code can see.

Types, values and namespaces are three separate worlds: ``type X`` and
``const X`` may stand side by side. Scopes are filled while the file is
walked and asked only afterwards, so a name may be used above its
declaration.
"""

from collections.abc import Collection
from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal

if TYPE_CHECKING:
    from tree_sitter import Node

Space = Literal["value", "type", "namespace"]

VALUE: tuple[Space, ...] = ("value",)
TYPE: tuple[Space, ...] = ("type",)
CLASS: tuple[Space, ...] = ("value", "type")
NAMESPACE_ONLY: tuple[Space, ...] = ("namespace",)
NAMESPACE: tuple[Space, ...] = ("value", "namespace")
EVERY: tuple[Space, ...] = ("value", "type", "namespace")

# Further out, a name counts as unknown: code that is nested this deep
# was made to be slow.
_MAX_LOOKUPS = 200


@dataclass(eq=False, slots=True)
class Binding:
    """What is known of a declared name. Nothing: it only hides others."""

    # A top-level definition of this file.
    own: str | None = None
    # An imported name, or None and the module itself.
    module: str | None = None
    imported: str | None = None
    # The stated type, or the class of the ``new`` it was set from, with
    # the scope to look its names up in.
    stated: "tuple[Node, Scope] | None" = None
    built: "tuple[Node, Scope] | None" = None
    is_constant: bool = False


class Scope:
    """The names declared in one place, and the scope around it."""

    __slots__ = (
        "_bodies",
        "_names",
        "_narrowed",
        "_parent",
        "conditional",
        "function",
        "hides_all",
    )

    def __init__(
        self,
        parent: "Scope | None" = None,
        *,
        is_function: bool = False,
        is_conditional: bool = False,
        hides_all: bool = False,
    ) -> None:
        self._parent = parent
        self._names: dict[tuple[Space, str], Binding] = {}
        # What ``instanceof`` was asked of: ``a.b`` is ("a", "b").
        self._narrowed: set[tuple[str, ...]] = set()
        # The insides of namespaces and enums; those of one name share one.
        self._bodies: dict[str, Scope] = {}
        # Inside ``with``, any name may be a property of the object.
        self.hides_all = hides_all

        # Where ``var`` ends up: in the function around, or the file.
        self.function: Scope = (
            self if is_function or parent is None else parent.function
        )
        # Where ``infer X`` ends up.
        self.conditional: Scope = (
            self if is_conditional or parent is None else parent.conditional
        )

    def declare(
        self,
        name: str,
        spaces: Collection[Space],
        binding: Binding,
    ) -> None:
        for space in spaces:
            known = self._names.get((space, name))

            if known is not None:
                # Two declarations: only what both say is certain.
                same = known.own is not None and known.own == binding.own
                self._names[space, name] = Binding(
                    own=known.own if same else None,
                )

            else:
                self._names[space, name] = binding

    def find(
        self,
        name: str,
        spaces: Collection[Space],
    ) -> Binding | None:
        """The nearest declaration in the first of the spaces with one."""

        for space in spaces:
            scope: Scope | None = self

            for _ in range(_MAX_LOOKUPS):
                if scope is None or scope.hides_all:
                    break

                found = scope._names.get((space, name))

                if found is not None:
                    return found

                scope = scope._next()

        return None

    def narrow(
        self,
        path: tuple[str, ...],
    ) -> None:
        """Here an object may be of a class below the one it is said to be."""

        self._narrowed.add(path)

    def is_narrowed(
        self,
        path: tuple[str, ...],
    ) -> bool:
        """Whether that is so for an object that ``path`` goes through."""

        scope: Scope | None = self

        for _ in range(_MAX_LOOKUPS):
            if scope is None or scope.hides_all:
                break

            if scope._narrowed and any(
                path[:length] in scope._narrowed
                for length in range(1, len(path))
            ):
                return True

            if ("value", path[0]) in scope._names:
                break

            scope = scope._next()

        return False

    def _next(
        self,
    ) -> "Scope | None":
        """The next scope out that says anything."""

        found = self._parent
        passed = [self]

        while found is not None and not (
            found._names or found._narrowed or found.hides_all
        ):
            passed.append(found)
            found = found._parent

        # The next lookup skips the scopes in between.
        for scope in passed:
            scope._parent = found

        return found

    def declared(
        self,
    ) -> dict[tuple[Space, str], Binding]:
        return self._names

    def body(
        self,
        name: str,
    ) -> "Scope":
        """The inside of a namespace or enum declared here."""

        if name not in self._bodies:
            self._bodies[name] = Scope(self, is_function=True)

        return self._bodies[name]
