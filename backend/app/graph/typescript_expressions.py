"""What the walk does at expressions, blocks, types and JSX."""

from collections.abc import Mapping
from dataclasses import replace
from typing import TYPE_CHECKING

from app.graph.typescript_names import module_member
from app.graph.typescript_nodes import (
    FUNCTIONS,
    SAME_VALUE,
    fixed_string,
    imported_module,
    member_name,
    parts_of,
    split_pattern,
    text_of,
    unwrapped,
    value_inside,
)
from app.graph.typescript_scopes import (
    EVERY,
    NAMESPACE_ONLY,
    TYPE,
    VALUE,
    Binding,
    Scope,
)
from app.graph.typescript_walk import (
    ModuleUsed,
    Place,
    Walk,
    name_role,
)
from app.graph.uses import CallShape, UseKind

if TYPE_CHECKING:
    from tree_sitter import Node

    from app.graph.typescript_walk import Handler


def _name(
    walk: Walk,
    node: "Node",
    place: Place,
) -> None:
    walk.note(node, place, VALUE)


def _type_name(
    walk: Walk,
    node: "Node",
    place: Place,
) -> None:
    walk.note(node, place, TYPE, kind="type")


def _member(
    walk: Walk,
    node: "Node",
    place: Place,
) -> None:
    """``a.b``, or ``a["b"]``."""

    if node.id in walk.types and _module_type(walk, node, place):
        return

    index = node.child_by_field_name("index")
    member = index or member_name(node)

    if member is None or (index is not None and fixed_string(index) is None):
        walk.visit(node.named_children, place)

        return

    walk.note(node, place, VALUE, at=member)
    walk.visit([node.child_by_field_name("object")], place)


def _module_type(
    walk: Walk,
    node: "Node",
    place: Place,
) -> bool:
    """``import("m").Type``, or ``typeof import("m").value``."""

    module, names = module_member(node)

    if module is None or place.is_loose:
        return False

    is_value = place.kind == "type"
    spaces = VALUE if is_value else TYPE
    part: Node | None = node

    # From the last name to the first: those before it are namespaces.
    for count in range(len(names), 0, -1):
        if part is None:
            break

        written = member_name(part) or part
        role = walk.roles.get(part.id) or name_role(written, "type")
        walk.modules_used.append(
            ModuleUsed(
                module,
                names[0],
                place,
                role,
                members=names[1:count],
                spaces=spaces,
            ),
        )
        spaces = spaces if is_value else NAMESPACE_ONLY
        part = part.child_by_field_name("object")

    walk.visit([part], place)

    return True


def _qualified(
    walk: Walk,
    node: "Node",
    place: Place,
) -> None:
    """``ns.Type`` in a type, or ``B.C`` in ``import A = B.C``."""

    left = node.child_by_field_name("module")

    if left is None:
        left = node.child_by_field_name("object")

    if left is None:
        return

    kind: UseKind = (
        "type" if node.type == "nested_type_identifier" else place.kind
    )
    spaces = TYPE if node.type == "nested_type_identifier" else EVERY
    walk.note(node, place, spaces, at=node.named_children[-1], kind=kind)

    if left.type == "identifier":
        walk.note(left, place, NAMESPACE_ONLY, kind=kind)

    else:
        walk.visit([left], place)


def _wrapper(
    walk: Walk,
    node: "Node",
    place: Place,
) -> None:
    """``(x)`` is used for whatever is done with it."""

    role = walk.roles.get(node.id)
    inner = value_inside(node)

    if role is not None and inner is not None:
        walk.roles[inner.id] = role

    walk.visit(node.named_children, place)


def _call(
    walk: Walk,
    node: "Node",
    place: Place,
) -> None:
    function = node.child_by_field_name("function")

    if function is None:
        return

    walk.give_role(function, "call", node, call=_call_shape(node))

    if function.type == "super":
        walk.note(function, place, VALUE)

    _lazy_component(walk, node, function, place)
    _module_callback(walk, node, function)
    walk.visit(node.named_children, place)


def _call_shape(
    call: "Node",
) -> CallShape | None:
    arguments = call.child_by_field_name("arguments")

    if arguments is None:
        # ``new Store``
        return CallShape(0)

    # After a mistake, the arguments may not be where they seem to be.
    if arguments.type != "arguments" or arguments.has_error:
        return None

    given = parts_of(arguments)
    spread = sum(part.type == "spread_element" for part in given)

    return CallShape(len(given) - spread, has_star=spread > 0)


def _lazy_component(
    walk: Walk,
    call: "Node",
    function: "Node",
    place: Place,
) -> None:
    """``lazy(() => import("m"))`` shows what m exports as default."""

    if text_of(function) not in {"lazy", "React.lazy"} or place.is_loose:
        return

    arguments = call.child_by_field_name("arguments")
    loader = parts_of(arguments)[:1] if arguments is not None else []

    if not loader or loader[0].type != "arrow_function":
        return

    body = loader[0].child_by_field_name("body")
    loaded = None if body is None else unwrapped(body)
    module = None if loaded is None else imported_module(loaded)

    if module is None or loaded is None:
        return

    walk.modules_used.append(
        ModuleUsed(
            module,
            "default",
            place,
            name_role(loaded, "import"),
            by=text_of(function).partition(".")[0],
        ),
    )


def _module_callback(
    walk: Walk,
    call: "Node",
    function: "Node",
) -> None:
    """``import("m").then((m) => ...)`` gives the module to a function."""

    if function.type != "member_expression":
        return

    source = function.child_by_field_name("object")
    method = function.child_by_field_name("property")
    arguments = call.child_by_field_name("arguments")

    if (
        source is None
        or method is None
        or text_of(method) != "then"
        or arguments is None
    ):
        return

    module = imported_module(unwrapped(source))

    for callback in parts_of(arguments)[:1]:
        if module is not None and callback.type in FUNCTIONS:
            walk.given_module[callback.id] = module


def _new(
    walk: Walk,
    node: "Node",
    place: Place,
) -> None:
    walk.give_role(
        node.child_by_field_name("constructor"),
        "call",
        node,
        builds=True,
        call=_call_shape(node),
    )
    walk.visit(node.named_children, place)


def _assignment(
    walk: Walk,
    node: "Node",
    place: Place,
) -> None:
    left = node.child_by_field_name("left")

    if left is not None:
        _note_assigned(walk, left, place)

    walk.visit(node.named_children, place)


def _note_assigned(
    walk: Walk,
    target: "Node",
    place: Place,
) -> None:
    names, _ = split_pattern(target)
    walk.assigned.extend((text_of(name), place.scope) for name in names)


def _block(
    walk: Walk,
    node: "Node",
    place: Place,
) -> None:
    walk.visit(
        node.named_children,
        replace(place, scope=Scope(place.scope), is_top=False),
    )


def _for_in(
    walk: Walk,
    node: "Node",
    place: Place,
) -> None:
    left = node.child_by_field_name("left")
    kind = node.child_by_field_name("kind")
    inner = replace(place, scope=Scope(place.scope), is_top=False)

    if left is None:
        return

    if kind is None:
        _note_assigned(walk, left, place)
        walk.visit([left], inner)

    else:
        names, code = split_pattern(left)
        scope = inner.scope

        if text_of(kind) == "var":
            scope = scope.function

        for name in names:
            scope.declare(text_of(name), VALUE, Binding())

        walk.visit(code, inner)

    walk.visit(
        [
            node.child_by_field_name("right"),
            node.child_by_field_name("body"),
        ],
        inner,
    )


def _catch(
    walk: Walk,
    node: "Node",
    place: Place,
) -> None:
    caught = node.child_by_field_name("parameter")
    inner = replace(place, scope=Scope(place.scope), is_top=False)
    names, code = split_pattern(caught) if caught is not None else ([], [])

    for name in names:
        inner.scope.declare(text_of(name), VALUE, Binding())

    walk.visit(
        [
            *code,
            node.child_by_field_name("type"),
            node.child_by_field_name("body"),
        ],
        inner,
    )


def _with(
    walk: Walk,
    node: "Node",
    place: Place,
) -> None:
    hidden = replace(
        place,
        scope=Scope(place.scope, hides_all=True),
        is_top=False,
    )
    walk.visit([node.child_by_field_name("object")], place)
    walk.visit([node.child_by_field_name("body")], hidden)


def _conditional_type(
    walk: Walk,
    node: "Node",
    place: Place,
) -> None:
    scope = Scope(place.scope, is_conditional=True)
    walk.visit(node.named_children, replace(place, scope=scope))


def _infer(
    walk: Walk,
    node: "Node",
    place: Place,
) -> None:
    name, *rest = parts_of(node)
    place.scope.conditional.declare(text_of(name), TYPE, Binding())
    walk.visit(rest, place)


def _mapped_type(
    walk: Walk,
    node: "Node",
    place: Place,
) -> None:
    """``K in keyof T``, in a scope of its own."""

    name = node.child_by_field_name("name")

    if name is not None:
        place.scope.declare(text_of(name), TYPE, Binding())

    _all_but_name(walk, node, place)


def _all_but_name(
    walk: Walk,
    node: "Node",
    place: Place,
) -> None:
    """The name is a parameter's, or only says what a part is for."""

    name = node.child_by_field_name("name")

    walk.visit(
        [
            child
            for child in node.named_children
            if name is None or child.id != name.id
        ],
        place,
    )


def _type_query(
    walk: Walk,
    node: "Node",
    place: Place,
) -> None:
    walk.visit(node.named_children, replace(place, kind="type"))


def _bases(
    walk: Walk,
    node: "Node",
    place: Place,
) -> None:
    """``extends`` and ``implements``, of classes and interfaces."""

    for child in node.named_children:
        if child.type != "type_arguments":
            base = child

            if child.type == "generic_type":
                base = child.named_children[0]

            walk.give_role(base, "base")

        walk.visit([child], place)


def _element(
    walk: Walk,
    node: "Node",
    place: Place,
) -> None:
    """The opening tag of a JSX element, or all of ``<Foo/>``."""

    name = node.child_by_field_name("name")

    if name is not None and (
        name.type == "member_expression"
        or (name.type == "identifier" and not _is_html(text_of(name)))
    ):
        walk.give_role(
            name,
            "call",
            node,
            call=CallShape(1, is_element=True),
        )
        walk.visit([name], place)

    _all_but_name(walk, node, place)


def _is_html(
    name: str,
) -> bool:
    return name[:1].islower() or "-" in name


def _nothing(
    walk: Walk,
    node: "Node",
    place: Place,
) -> None:
    """A closing tag says nothing that its opening tag does not."""


EXPRESSIONS: "Mapping[str, Handler]" = {
    "identifier": _name,
    "shorthand_property_identifier": _name,
    "shorthand_property_identifier_pattern": _name,
    "member_expression": _member,
    "subscript_expression": _member,
    "call_expression": _call,
    "new_expression": _new,
    "assignment_expression": _assignment,
    "statement_block": _block,
    "switch_body": _block,
    "for_statement": _block,
    "for_in_statement": _for_in,
    "catch_clause": _catch,
    "with_statement": _with,
    "type_identifier": _type_name,
    "nested_type_identifier": _qualified,
    "nested_identifier": _qualified,
    "conditional_type": _conditional_type,
    "infer_type": _infer,
    "index_signature": _block,
    "mapped_type_clause": _mapped_type,
    "type_query": _type_query,
    "type_predicate": _all_but_name,
    # In a tuple type; those of functions never come here.
    "required_parameter": _all_but_name,
    "optional_parameter": _all_but_name,
    "extends_clause": _bases,
    "implements_clause": _bases,
    "extends_type_clause": _bases,
    "jsx_opening_element": _element,
    "jsx_self_closing_element": _element,
    "jsx_closing_element": _nothing,
    **dict.fromkeys(SAME_VALUE, _wrapper),
}
