"""Explain the names of a TypeScript file, once its scopes are known."""

from collections.abc import Collection
from typing import TYPE_CHECKING

from app.graph.typescript_nodes import (
    CASTS,
    MAX_STEPS,
    WRAPPERS,
    awaited_module,
    cast_type,
    fixed_name,
    named_type,
    text_of,
    value_inside,
)
from app.graph.typescript_scopes import (
    NAMESPACE_ONLY,
    TYPE,
    VALUE,
    Binding,
    Scope,
    Space,
)
from app.graph.typescript_terms import (
    Above,
    Imported,
    InstanceOf,
    Own,
    Term,
)
from app.graph.typescript_walk import This

if TYPE_CHECKING:
    from tree_sitter import Node

_CHAINS = frozenset(
    {
        "member_expression",
        "subscript_expression",
        "nested_identifier",
        "nested_type_identifier",
    },
)
_NAMES = frozenset(
    {
        "identifier",
        "type_identifier",
        "shorthand_property_identifier",
        "shorthand_property_identifier_pattern",
    },
)


def term_of(
    node: "Node",
    scope: Scope,
    this: This | None,
    spaces: Collection[Space],
    further: tuple[str, ...] = (),
) -> Term | None:
    """What a piece of code names; None if its file does not say.

    ``further`` are members taken from it: ``const { a } = node``.
    """

    members = list(reversed(further))

    # Longer chains lead nowhere, and would take time for each link.
    for _ in range(MAX_STEPS):
        if node.type in _CHAINS:
            left, member = _split_chain(node)

            if left is None or member is None:
                return None

            members.append(member)
            node = left

            if spaces != VALUE:
                spaces = NAMESPACE_ONLY

        elif node.type in CASTS and (stated := cast_type(node)) is not None:
            of = type_term(stated, scope)

            # The object itself is no definition, only its members are.
            if of is None or not members:
                return None

            return Term(InstanceOf(of), tuple(reversed(members)))

        elif node.type in WRAPPERS or node.type in CASTS:
            inner = value_inside(node)

            if inner is None:
                return None

            node = inner

        else:
            break

    return _start(node, scope, this, spaces, tuple(reversed(members)))


def _split_chain(
    node: "Node",
) -> "tuple[Node | None, str | None]":
    """``a.b`` is a and "b"."""

    left = node.child_by_field_name("object")

    if left is None:
        left = node.child_by_field_name("module")

    for field in ("property", "index", "name"):
        member = node.child_by_field_name(field)

        if member is not None:
            # ``a[b]`` says nothing, unlike ``a["b"]``.
            is_code = field == "index" and member.type == "identifier"

            return left, None if is_code else fixed_name(member)

    return left, None


def _start(
    node: "Node",
    scope: Scope,
    this: This | None,
    spaces: Collection[Space],
    members: tuple[str, ...],
) -> Term | None:
    """What a chain of members starts from."""

    if node.type in _NAMES:
        binding = scope.find(text_of(node), spaces)

        return None if binding is None else _bound(binding, members)

    if node.type == "super" and this is not None:
        # ``super()`` runs the constructor.
        return Term(
            Above(this.class_name, this.is_static),
            members or ("constructor",),
        )

    if not members:
        return None

    if node.type == "this" and this is not None:
        of = Term(Own(this.class_name))

        return Term(of.start if this.is_static else InstanceOf(of), members)

    if node.type == "new_expression":
        built = node.child_by_field_name("constructor")
        held = None if built is None else _built(built, scope)

        return None if held is None else Term(held, members)

    module = awaited_module(node)

    return None if module is None else Term(Imported(module, None), members)


def _bound(
    binding: Binding,
    members: tuple[str, ...],
) -> Term | None:
    if binding.own is not None:
        return Term(Own(binding.own), members)

    if binding.module is not None:
        return Term(Imported(binding.module, binding.imported), members)

    held = held_by(binding) if members else None

    return None if held is None else Term(held, members)


def held_by(
    binding: Binding,
) -> InstanceOf | None:
    """The class of the object in a variable."""

    if binding.stated is not None:
        of = type_term(*binding.stated)

        return None if of is None else InstanceOf(of)

    return None if binding.built is None else _built(*binding.built)


def _built(
    constructor: "Node",
    scope: Scope,
) -> InstanceOf | None:
    of = path_term(constructor, scope)

    return None if of is None else InstanceOf(of, is_exact=True)


def type_term(
    stated: "Node",
    scope: Scope,
) -> Term | None:
    """The class or type that a type annotation names."""

    name = named_type(stated)

    return None if name is None else path_term(name, scope)


def path_term(
    node: "Node",
    scope: Scope,
) -> Term | None:
    """``C`` or ``ns.C``, where the first name is no other object.

    What type an object has is not looked at here, so that explaining a
    name never goes round in a circle.
    """

    members: list[str] = []
    spaces: Collection[Space] = VALUE

    if node.type == "type_identifier":
        spaces = TYPE

    elif node.type == "nested_type_identifier":
        spaces = NAMESPACE_ONLY

    for _ in range(MAX_STEPS):
        if node.type not in _CHAINS:
            break

        left, member = _split_chain(node)

        if left is None or member is None:
            return None

        members.append(member)
        node = left

    if node.type not in _NAMES:
        return None

    binding = scope.find(text_of(node), spaces)

    if binding is None or (binding.own is None and binding.module is None):
        return None

    return _bound(binding, tuple(reversed(members)))
