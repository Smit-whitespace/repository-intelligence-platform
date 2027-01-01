"""One walk over a TypeScript file: its scopes, and where names stand.

What a name means can only be said when every declaration has been seen,
so the walk notes each place with its scope, and ``typescript_names``
explains them afterwards. The walk keeps its own stack, so deeply nested
code costs no recursion. The handlers of the single kinds of code are in
``typescript_declarations``, ``typescript_classes``,
``typescript_branches`` and ``typescript_expressions``.
"""

from collections.abc import Callable, Collection, Iterable, Mapping
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING

from app.graph.typescript_nodes import (
    end_line_of,
    line_of,
    parts_of,
    text_of,
)
from app.graph.typescript_scopes import EVERY, VALUE, Binding, Scope, Space
from app.graph.uses import CallShape, UseKind

if TYPE_CHECKING:
    from tree_sitter import Node

    Handler = Callable[["Walk", Node, "Place"], None]

_LOOSE_NAMES = frozenset(
    {
        "identifier",
        "type_identifier",
        "shorthand_property_identifier",
        "shorthand_property_identifier_pattern",
    },
)
# In these, ``import("m").Name`` is a type and not a promise's member.
_TYPE_PLACES = frozenset(
    {
        "array_type",
        "conditional_type",
        "constraint",
        "default_type",
        "function_type",
        "implements_clause",
        "index_type_query",
        "intersection_type",
        "lookup_type",
        "mapped_type_clause",
        "optional_type",
        "parenthesized_type",
        "readonly_type",
        "rest_type",
        "tuple_type",
        "type_alias_declaration",
        "type_annotation",
        "type_arguments",
        "type_predicate",
        "type_query",
        "union_type",
    },
)
_TYPE_COMES_SECOND = frozenset({"as_expression", "satisfies_expression"})


@dataclass(frozen=True, slots=True)
class This:
    """What ``this`` is: an object of a class, or the class itself."""

    class_name: str
    is_static: bool


@dataclass(frozen=True, slots=True)
class Place:
    """What the code around a node says about it."""

    scope: Scope
    inside: str = ""
    this: This | None = None
    # At the top level, where declarations are definitions.
    is_top: bool = False
    # In ``typeof x`` every name is part of a type.
    kind: UseKind = "name"
    # Between the pieces of code that could not be read.
    is_loose: bool = False


@dataclass(frozen=True, slots=True)
class Role:
    """What the code around says a value is used for."""

    kind: UseKind
    line: int
    end_line: int
    builds: bool = False
    call: CallShape | None = None


def name_role(
    node: "Node",
    kind: UseKind = "name",
) -> Role:
    """What a name is used for when the code around says nothing."""

    return Role(kind, line_of(node), line_of(node))


@dataclass(frozen=True, slots=True)
class Noted:
    """A name in the code, before it is explained."""

    node: "Node"
    place: Place
    spaces: Collection[Space]
    role: Role
    # Further members of what the node is: ``const { a } = node``.
    members: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class ModuleUsed:
    """An export that is used where its module is imported."""

    module: str
    name: str
    place: Place
    role: Role
    # The function that uses it, where only React's own is meant.
    by: str | None = None
    members: tuple[str, ...] = ()
    spaces: Collection[Space] = VALUE


@dataclass(frozen=True, slots=True)
class NotedMember:
    is_method: bool
    stated: "Node | None" = None
    value: "Node | None" = None


@dataclass(frozen=True, slots=True)
class NotedClass:
    base: "Node | None"
    has_base: bool
    # Where the base and the types of the members are looked up.
    place: Place
    members: dict[tuple[str, bool], NotedMember]


def declare(
    place: Place,
    name: "Node",
    spaces: Collection[Space],
) -> None:
    """Declare a name, which is a definition at the top level."""

    text = text_of(name)
    own = text if place.is_top else None
    place.scope.declare(text, spaces, Binding(own=own))


class Walk:
    """The state of the walk, and what it has found."""

    def __init__(
        self,
        handlers: "Mapping[str, Handler]",
        module: Scope,
    ) -> None:
        self._handlers = handlers
        self._stack: list[tuple[Node, Place]] = []
        self.module = module
        self.noted: list[Noted] = []
        # What is used of ``import("m")`` without a name for the module.
        self.modules_used: list[ModuleUsed] = []
        self.classes: dict[str, list[NotedClass]] = {}
        # Variables that something is assigned to later.
        self.assigned: list[tuple[str, Scope]] = []

        # Said by a parent about nodes that are still to come.
        self.roles: dict[int, Role] = {}
        # The definition that a function, class or object is.
        self.defined: dict[int, str] = {}
        # Members of an object that a later ``...x`` may replace.
        self.replaced: set[str] = set()
        # Computed names of methods. They are code outside the class.
        self.names_visited: set[int] = set()
        # Nodes that look like values but are types: ``import("m").T``.
        self.types: set[int] = set()
        # Functions that are given a module: ``import("m").then(f)``.
        self.given_module: dict[int, str] = {}

    def run(
        self,
        root: "Node",
    ) -> None:
        self.visit([root], Place(self.module, is_top=True))

        while self._stack:
            node, place = self._stack.pop()

            if node.type == "ERROR":
                self._damaged(node, place)

                continue

            if place.is_loose and node.type in _LOOSE_NAMES:
                # It may be a declaration that was not understood, unless
                # it is called.
                if node.id not in self.roles:
                    self._declare_unsure(node, place)

                continue

            if node.type in _TYPE_PLACES:
                self.types.update(child.id for child in node.named_children)

            elif node.type in _TYPE_COMES_SECOND:
                self.types.update(child.id for child in parts_of(node)[1:])

            handler = self._handlers.get(node.type)

            if handler is not None:
                handler(self, node, place)

            elif node.named_child_count:
                self.visit(
                    node.named_children,
                    replace(place, is_top=False) if place.is_top else place,
                )

    def visit(
        self,
        nodes: "Iterable[Node | None]",
        place: Place,
    ) -> None:
        """Come to these nodes later. The order does not matter."""

        self._stack.extend((node, place) for node in nodes if node is not None)

    def note(
        self,
        node: "Node",
        place: Place,
        spaces: Collection[Space],
        *,
        at: "Node | None" = None,
        kind: UseKind | None = None,
        members: tuple[str, ...] = (),
    ) -> None:
        """Note a name; ``at`` is where it is written, if not all of it."""

        if place.is_loose:
            return

        role = self.roles.get(node.id) if not members else None

        if role is None:
            role = name_role(at or node, kind or place.kind)

        self.noted.append(Noted(node, place, spaces, role, members))

    def give_role(
        self,
        node: "Node | None",
        kind: UseKind,
        whole: "Node | None" = None,
        *,
        builds: bool = False,
        call: CallShape | None = None,
    ) -> None:
        """Say what a node is used for; ``whole`` gives a call's lines."""

        if node is not None:
            self.roles[node.id] = Role(
                kind,
                line_of(whole or node),
                end_line_of(whole) if whole is not None else line_of(node),
                builds,
                call,
            )

    def _damaged(
        self,
        error: "Node",
        place: Place,
    ) -> None:
        """Go on inside code that could not be read.

        Whole statements in it are read as usual. Any other name may be
        a declaration, a parameter for one, that hides an outer name.
        """

        for part in error.named_children:
            is_whole = part.type.endswith(("_statement", "_declaration"))

            self.visit(
                [part],
                replace(place, is_loose=place.is_loose or not is_whole),
            )

    @staticmethod
    def _declare_unsure(
        node: "Node",
        place: Place,
    ) -> None:
        for scope in {place.scope, place.scope.function}:
            scope.declare(text_of(node), EVERY, Binding())
