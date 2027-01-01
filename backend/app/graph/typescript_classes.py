"""What the walk does at classes, and what it notes of them."""

from dataclasses import replace
from typing import TYPE_CHECKING

from app.graph.typescript_nodes import (
    FUNCTIONS,
    fixed_name,
    has_word,
    text_of,
    unwrapped,
)
from app.graph.typescript_scopes import CLASS, Binding, Scope
from app.graph.typescript_walk import (
    NotedClass,
    NotedMember,
    Place,
    This,
    Walk,
    declare,
)

if TYPE_CHECKING:
    from tree_sitter import Node

# Any of them makes a constructor's parameter a field of the class.
_FIELD_WORDS = ("accessibility_modifier", "override_modifier", "readonly")


def class_declared(
    walk: Walk,
    node: "Node",
    place: Place,
) -> None:
    name = node.child_by_field_name("name")
    listed = walk.defined.get(node.id)
    scope = Scope(place.scope)

    if name is not None:
        if node.type == "class":
            # Only the class itself sees its name.
            scope.declare(text_of(name), CLASS, Binding())

        else:
            declare(place, name, CLASS)
            listed = text_of(name) if place.is_top else None

    inner = replace(
        place,
        scope=scope,
        inside=listed or place.inside,
        is_top=False,
    )
    base = _base(node)
    noted = NotedClass(
        base,
        # With an error in the class, there may be one.
        base is not None or node.has_error,
        inner,
        {},
    )

    if listed is not None:
        walk.classes.setdefault(listed, []).append(noted)

    for child in node.named_children:
        if child.type != "class_body":
            if name is None or child.id != name.id:
                walk.visit([child], inner)

            continue

        for member in child.named_children:
            _member(walk, member, inner, noted, listed)


def _base(
    node: "Node",
) -> "Node | None":
    if node.has_error:
        # Members may be missing, and must not be taken for the base's.
        return None

    for heritage in node.named_children:
        if heritage.type == "class_heritage":
            for clause in heritage.named_children:
                if clause.type == "extends_clause":
                    return clause.child_by_field_name("value")

    return None


def _member(
    walk: Walk,
    member: "Node",
    place: Place,
    noted: NotedClass,
    listed: str | None,
) -> None:
    """One member of a class; ``listed`` is the class's definition.

    ``this`` in ``place`` is that of the code around the class. A class
    that is no definition has a ``this`` too, of which nothing is known.
    """

    if member.type == "decorator":
        walk.visit([member], place)

        return

    if member.type == "class_static_block":
        _static_block(walk, member, place, listed)

        return

    name_node = member.child_by_field_name("name")
    name = fixed_name(name_node)
    is_static = has_word(member, "static")
    inner = replace(
        place,
        this=None if listed is None else This(listed, is_static),
    )

    if listed is not None and name is not None:
        inner = replace(inner, inside=f"{listed}.{name}")

    if member.type == "public_field_definition":
        if name is not None:
            noted.members[name, is_static] = _field(member)

        for child in member.named_children:
            is_name = name_node is not None and child.id == name_node.id
            # A computed name is code outside the field.
            walk.visit([child], place if is_name else inner)

        return

    if name is not None:
        noted.members[name, is_static] = NotedMember(is_method=True)

        if name == "constructor":
            _parameter_fields(member, noted)

    elif name_node is not None:
        walk.names_visited.add(name_node.id)
        walk.visit([name_node], place)

    walk.visit([member], inner)


def _field(
    field: "Node",
) -> NotedMember:
    value = field.child_by_field_name("value")

    return NotedMember(
        value is not None and unwrapped(value).type in FUNCTIONS,
        field.child_by_field_name("type"),
        value,
    )


def _static_block(
    walk: Walk,
    block: "Node",
    place: Place,
    listed: str | None,
) -> None:
    this = None if listed is None else This(listed, True)
    body = block.child_by_field_name("body")
    scope = Scope(place.scope, is_function=True)

    walk.visit(
        [] if body is None else body.named_children,
        replace(place, scope=scope, this=this),
    )


def _parameter_fields(
    constructor: "Node",
    noted: NotedClass,
) -> None:
    """``constructor(private store: Store)`` also declares a field."""

    parameters = constructor.child_by_field_name("parameters")

    for item in [] if parameters is None else parameters.named_children:
        name = fixed_name(item.child_by_field_name("pattern"))

        if name is not None and has_word(item, *_FIELD_WORDS):
            noted.members[name, False] = NotedMember(
                is_method=False,
                stated=item.child_by_field_name("type"),
            )
