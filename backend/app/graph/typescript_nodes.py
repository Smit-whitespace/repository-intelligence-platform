"""Small questions about the nodes of a TypeScript syntax tree."""

from collections.abc import Iterator
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from tree_sitter import Node

FUNCTIONS = frozenset(
    {
        "function_declaration",
        "generator_function_declaration",
        "function_signature",
        "function_expression",
        "generator_function",
        "arrow_function",
    },
)
CLASSES = frozenset(
    {
        "class_declaration",
        "abstract_class_declaration",
        "class",
    },
)
# Around a value without changing what it is: ``(x)``, ``x!``.
WRAPPERS = frozenset(
    {
        "parenthesized_expression",
        "non_null_expression",
        "satisfies_expression",
        "instantiation_expression",
    },
)
CASTS = frozenset({"as_expression", "type_assertion"})
_NAMES = frozenset(
    {
        "identifier",
        "property_identifier",
        "private_property_identifier",
        "shorthand_property_identifier",
        "shorthand_property_identifier_pattern",
        "type_identifier",
    },
)
_NO_TYPE = frozenset({"null", "undefined"})

# A value in more wrappers than this is not looked into.
MAX_STEPS = 32


def text_of(
    node: "Node",
) -> str:
    return (node.text or b"").decode("utf-8")


def line_of(
    node: "Node",
) -> int:
    return node.start_point.row + 1


def end_line_of(
    node: "Node",
) -> int:
    return node.end_point.row + 1


def parts_of(
    node: "Node",
) -> "list[Node]":
    """The named children, without comments."""

    return [child for child in node.named_children if child.type != "comment"]


def has_word(
    node: "Node",
    *words: str,
) -> bool:
    """Whether a keyword stands directly in a node."""

    return any(child.type in words for child in node.children)


def fixed_string(
    node: "Node",
) -> str | None:
    """The text of a plain string; None with escapes or ``${}``."""

    if node.type not in {"string", "template_string"}:
        return None

    if any(part.type != "string_fragment" for part in node.named_children):
        return None

    return text_of(node)[1:-1]


def fixed_name(
    node: "Node | None",
) -> str | None:
    """The name of a member; None for ``[computed]`` and numbers."""

    if node is None:
        return None

    return text_of(node) if node.type in _NAMES else fixed_string(node)


def unwrapped(
    node: "Node",
) -> "Node":
    """The value inside parentheses, ``as T``, ``!`` and the like."""

    for _ in range(MAX_STEPS):
        if node.type not in WRAPPERS and node.type not in CASTS:
            break

        inner = value_inside(node)

        if inner is None:
            break

        node = inner

    return node


def value_inside(
    wrapper: "Node",
) -> "Node | None":
    parts = parts_of(wrapper)

    if wrapper.type == "type_assertion":
        # <T>value
        parts = parts[1:]

    return parts[0] if parts else None


def cast_type(
    cast: "Node",
) -> "Node | None":
    """The type in ``x as T``; None for ``as const``."""

    parts = parts_of(cast)

    if cast.type == "type_assertion":
        return parts[0] if len(parts) > 1 else None

    return parts[1] if len(parts) > 1 else None


def maker_of(
    value: "Node",
) -> "tuple[Node | None, Node | None]":
    """The type a value is cast to, or else the class in ``new C()``."""

    for _ in range(MAX_STEPS):
        stated = cast_type(value) if value.type in CASTS else None

        if stated is not None:
            return stated, None

        inner = (
            value_inside(value)
            if value.type in WRAPPERS or value.type in CASTS
            else None
        )

        if inner is None:
            break

        value = inner

    if value.type != "new_expression":
        return None, None

    return None, value.child_by_field_name("constructor")


def named_type(
    node: "Node",
) -> "Node | None":
    """The one name a stated type comes down to: ``C<T> | null`` is C."""

    for _ in range(MAX_STEPS):
        if node.type in {"type_identifier", "nested_type_identifier"}:
            return node

        parts = parts_of(node)

        if node.type == "union_type":
            parts = [part for part in parts if text_of(part) not in _NO_TYPE]

        elif node.type == "generic_type":
            parts = parts[:1]

        elif node.type not in {"type_annotation", "parenthesized_type"}:
            return None

        if len(parts) != 1:
            return None

        node = parts[0]

    return None


def imported_module(
    call: "Node",
) -> str | None:
    """The module of ``import("m")`` with a fixed string."""

    function = call.child_by_field_name("function")
    arguments = call.child_by_field_name("arguments")

    if (
        call.type != "call_expression"
        or function is None
        or function.type != "import"
        or arguments is None
    ):
        return None

    parts = parts_of(arguments)

    return fixed_string(parts[0]) if parts else None


def awaited_module(
    node: "Node",
) -> str | None:
    """The module that ``await import("m")`` gives."""

    if node.type != "await_expression":
        return None

    parts = parts_of(node)

    return imported_module(unwrapped(parts[0])) if parts else None


def split_pattern(
    pattern: "Node",
) -> "tuple[list[Node], list[Node]]":
    """The names a pattern binds, and the code in it: defaults, keys."""

    names: list[Node] = []
    code: list[Node] = []
    stack = [pattern]

    while stack:
        node = stack.pop()

        if node.type in {
            "identifier",
            "shorthand_property_identifier_pattern",
        }:
            names.append(node)

        elif node.type == "pair_pattern":
            for part in parts_of(node):
                is_code = part.type == "computed_property_name"
                (code if is_code else stack).append(part)

        elif node.type in {"assignment_pattern", "object_assignment_pattern"}:
            left = node.child_by_field_name("left")
            right = node.child_by_field_name("right")
            stack.extend([left] if left is not None else [])
            code.extend([right] if right is not None else [])

        elif node.type in {"object_pattern", "array_pattern", "rest_pattern"}:
            stack.extend(node.named_children)

        elif node.type not in {"property_identifier", "string", "number"}:
            code.append(node)

    return names, code


def taken_members(
    pattern: "Node",
) -> "Iterator[tuple[str, Node]]":
    """The members ``{ a, b: c, d = 1 }`` takes from an object."""

    if pattern.type != "object_pattern":
        return

    for part in pattern.named_children:
        place: Node | None = part

        if part.type == "object_assignment_pattern":
            place = part.child_by_field_name("left")

        elif part.type == "pair_pattern":
            place = part.child_by_field_name("key")

        elif part.type != "shorthand_property_identifier_pattern":
            continue

        name = fixed_name(place)

        if place is not None and name is not None:
            yield name, place
