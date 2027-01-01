"""What the walk does at declarations of variables, functions and types."""

from collections.abc import Iterable, Mapping
from dataclasses import replace
from typing import TYPE_CHECKING

from app.graph.typescript_classes import class_declared
from app.graph.typescript_nodes import (
    CLASSES,
    FUNCTIONS,
    awaited_module,
    fixed_name,
    has_word,
    maker_of,
    parts_of,
    split_pattern,
    taken_members,
    text_of,
    unwrapped,
)
from app.graph.typescript_scopes import (
    EVERY,
    NAMESPACE,
    TYPE,
    VALUE,
    Binding,
    Scope,
)
from app.graph.typescript_walk import (
    ModuleUsed,
    Place,
    Walk,
    declare,
    name_role,
)

if TYPE_CHECKING:
    from tree_sitter import Node

    from app.graph.typescript_walk import Handler


def _variables(
    walk: Walk,
    node: "Node",
    place: Place,
) -> None:
    scope = place.scope

    if node.type == "variable_declaration":
        scope = scope.function

    is_constant = has_word(node, "const")

    for child in node.named_children:
        if child.type == "variable_declarator":
            _variable(walk, child, place, scope, is_constant=is_constant)

        else:
            walk.visit([child], replace(place, is_top=False))


def _variable(
    walk: Walk,
    declarator: "Node",
    place: Place,
    scope: Scope,
    *,
    is_constant: bool,
) -> None:
    target = declarator.child_by_field_name("name")
    stated = declarator.child_by_field_name("type")
    value = declarator.child_by_field_name("value")

    if target is None:
        return

    names, code = split_pattern(target)
    inner = replace(place, is_top=False)

    if target.type == "identifier":
        name = text_of(target)
        own = name if place.is_top else None
        binding = _holding(place, stated, value, own)
        binding.is_constant = is_constant
        scope.declare(name, VALUE, binding)

        if place.is_top:
            inner = replace(inner, inside=name)

            if value is not None:
                walk.defined[unwrapped(value).id] = name

    else:
        for item in names:
            name = text_of(item)
            own = name if place.is_top else None
            scope.declare(name, VALUE, Binding(own=own))

        if value is not None:
            for member, written in taken_members(target):
                walk.note(value, inner, VALUE, at=written, members=(member,))

    walk.visit([*code, stated, value], inner)


def _holding(
    place: Place,
    stated: "Node | None",
    value: "Node | None",
    own: str | None = None,
) -> Binding:
    """A variable, with what is known of the value in it."""

    binding = Binding(own=own)

    built = None

    if stated is None and value is not None:
        stated, built = maker_of(value)
        binding.module = awaited_module(unwrapped(value))

    if stated is not None:
        binding.stated = (stated, place.scope)

    elif built is not None:
        binding.built = (built, place.scope)

    return binding


def _function(
    walk: Walk,
    node: "Node",
    place: Place,
) -> None:
    """A function, a method, or the type of one."""

    name = node.child_by_field_name("name")
    inner = replace(place, is_top=False)

    if name is None:
        pass

    elif node.type in FUNCTIONS:
        if node.type in {"function_expression", "generator_function"}:
            # Only the function itself sees its name.
            inner = replace(inner, scope=Scope(place.scope))
            inner.scope.declare(text_of(name), VALUE, Binding())

        else:
            declare(place, name, VALUE)

            if place.is_top:
                inner = replace(inner, inside=text_of(name))

    elif name.id not in walk.names_visited:
        # A computed name is code outside the function.
        walk.visit([name], inner)

    if node.type != "arrow_function" and node.type not in _KEEP_THIS:
        inner = replace(inner, this=None)

    inner = replace(inner, scope=Scope(inner.scope, is_function=True))
    module = walk.given_module.get(node.id)

    for child in node.named_children:
        if name is not None and child.id == name.id:
            continue

        if child.type == "formal_parameters":
            _parameters(walk, child, inner, module)

        elif child.type == "identifier" and (
            node.child_by_field_name("parameter") == child
        ):
            inner.scope.declare(
                text_of(child),
                VALUE,
                Binding(module=module),
            )

        elif child.type == "statement_block":
            # A function's parameters and variables share one scope.
            walk.visit(child.named_children, inner)

        else:
            walk.visit([child], inner)


# The class around has already said what ``this`` is in them.
_KEEP_THIS = frozenset(
    {
        "method_definition",
        "method_signature",
        "abstract_method_signature",
    },
)


def _parameters(
    walk: Walk,
    parameters: "Node",
    place: Place,
    module: str | None,
) -> None:
    for item in parameters.named_children:
        pattern = item.child_by_field_name("pattern")

        if pattern is None:
            walk.visit([item], place)

            continue

        stated = item.child_by_field_name("type")
        value = item.child_by_field_name("value")
        names, code = split_pattern(pattern)

        if pattern.type == "identifier":
            binding = _holding(place, stated, None)
            binding.module = module
            place.scope.declare(text_of(pattern), VALUE, binding)

        else:
            for name in names:
                place.scope.declare(text_of(name), VALUE, Binding())

            if module is not None and not place.is_loose:
                walk.modules_used.extend(
                    ModuleUsed(module, member, place, name_role(written))
                    for member, written in taken_members(pattern)
                )

        decorators = [
            child for child in item.named_children if child.type == "decorator"
        ]
        walk.visit([*decorators, *code, stated, value], place)
        # Only the first parameter is given the module.
        module = None


def _type_parameter(
    walk: Walk,
    node: "Node",
    place: Place,
) -> None:
    name = node.child_by_field_name("name")

    if name is not None:
        place.scope.declare(text_of(name), TYPE, Binding())

    walk.visit(
        [
            node.child_by_field_name("constraint"),
            node.child_by_field_name("value"),
        ],
        place,
    )


def _type(
    walk: Walk,
    node: "Node",
    place: Place,
) -> None:
    """An interface or a type alias."""

    name = node.child_by_field_name("name")
    inner = replace(place, scope=Scope(place.scope), is_top=False)

    if name is not None:
        declare(place, name, TYPE)

        if place.is_top:
            inner = replace(inner, inside=text_of(name))

    walk.visit(_without(node, [name]), inner)


def _enum(
    walk: Walk,
    node: "Node",
    place: Place,
) -> None:
    name = node.child_by_field_name("name")
    body = node.child_by_field_name("body")

    if name is None or body is None:
        return

    declare(place, name, EVERY)
    scope = place.scope.body(text_of(name))
    inner = replace(place, scope=scope, is_top=False)

    if place.is_top:
        inner = replace(inner, inside=text_of(name))

    for part in body.named_children:
        is_assigned = part.type == "enum_assignment"
        member = fixed_name(
            part.child_by_field_name("name") if is_assigned else part,
        )

        # The members see each other by their bare names.
        if member is not None:
            scope.declare(member, VALUE, Binding())

        if is_assigned:
            walk.visit([part.child_by_field_name("value")], inner)


def _namespace(
    walk: Walk,
    node: "Node",
    place: Place,
) -> None:
    """``namespace A.B {}``, or ``declare module "m" {}``."""

    name = node.child_by_field_name("name")
    body = node.child_by_field_name("body")
    inner = replace(place, this=None, is_top=False)
    scope = Scope(place.scope, is_function=True)

    if name is not None and name.type != "string":
        first, *others = text_of(name).split(".")

        if others:
            place.scope.declare(first.strip(), NAMESPACE, Binding())

        else:
            declare(place, name, NAMESPACE)

            if place.is_top:
                inner = replace(inner, inside=first)

        scope = place.scope

        for part in (first, *others):
            scope = scope.body(part.strip())

    walk.visit(
        [] if body is None else body.named_children,
        replace(inner, scope=scope),
    )


def _import_alias(
    walk: Walk,
    node: "Node",
    place: Place,
) -> None:
    """``import A = B.C``."""

    name, *rest = parts_of(node)
    place.scope.declare(text_of(name), EVERY, Binding())
    walk.visit(rest, replace(place, is_top=False))


def _export(
    walk: Walk,
    node: "Node",
    place: Place,
) -> None:
    if node.child_by_field_name("source") is not None:
        # The names in it belong to the other file.
        return

    if has_word(node, "namespace", "from"):
        return

    value = node.child_by_field_name("value")

    if value is not None and place.is_top:
        walk.defined[unwrapped(value).id] = "default"

    for child in node.named_children:
        if child.type == "export_clause":
            for specifier in child.named_children:
                name = specifier.child_by_field_name("name")

                if name is not None:
                    walk.note(name, place, EVERY)

        elif child.type == "identifier":
            # It may be a type: ``export default Props``.
            walk.note(child, place, EVERY)

        elif value is not None and child.id == value.id:
            inside = "default" if place.is_top else place.inside
            walk.visit([child], replace(place, inside=inside, is_top=False))

        else:
            walk.visit([child], place)


def _object(
    walk: Walk,
    node: "Node",
    place: Place,
) -> None:
    owner = walk.defined.get(node.id)
    before: set[str] = set()
    # What ``this`` is in an object is not followed.

    for child in node.named_children:
        key = child.child_by_field_name("key")
        name = fixed_name(key or child.child_by_field_name("name"))

        if child.type == "shorthand_property_identifier":
            name = text_of(child)

        if owner is not None and name is not None:
            before.add(f"{owner}.{name}")
            walk.replaced.discard(f"{owner}.{name}")

        elif child.type == "spread_element":
            walk.replaced |= before
            before = set()

        inner = place

        if owner is not None and name is not None:
            inner = replace(place, inside=f"{owner}.{name}")

        if child.type == "method_definition":
            inner = replace(inner, this=None)

        walk.visit([child], inner)


def _same_level(
    walk: Walk,
    node: "Node",
    place: Place,
) -> None:
    """``declare`` and the like: what is in it stays at the top level."""

    walk.visit(node.named_children, place)


def _nothing(
    walk: Walk,
    node: "Node",
    place: Place,
) -> None:
    """Imports are taken from the file's syntax."""


def _without(
    node: "Node",
    left_out: "Iterable[Node | None]",
) -> "list[Node]":
    known = {item.id for item in left_out if item is not None}

    return [child for child in node.named_children if child.id not in known]


DECLARATIONS: "Mapping[str, Handler]" = {
    "program": _same_level,
    "ambient_declaration": _same_level,
    "expression_statement": _same_level,
    "import_statement": _nothing,
    "import_alias": _import_alias,
    "export_statement": _export,
    "lexical_declaration": _variables,
    "variable_declaration": _variables,
    "interface_declaration": _type,
    "type_alias_declaration": _type,
    "enum_declaration": _enum,
    "internal_module": _namespace,
    "module": _namespace,
    "type_parameter": _type_parameter,
    "object": _object,
    **dict.fromkeys(CLASSES, class_declared),
    **dict.fromkeys(FUNCTIONS, _function),
    **dict.fromkeys(
        (
            "method_definition",
            "method_signature",
            "abstract_method_signature",
            "function_type",
            "constructor_type",
            "call_signature",
            "construct_signature",
        ),
        _function,
    ),
}
