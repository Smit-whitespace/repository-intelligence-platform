"""Small questions about the nodes of a TypeScript syntax tree."""

import re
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
CASTS = frozenset({"as_expression", "type_assertion"})
# Around a value without changing what it is: ``(x)``, ``x as T``.
WRAPPERS = CASTS | {
    "parenthesized_expression",
    "non_null_expression",
    "satisfies_expression",
}
# ``f<string>`` is still f, but no value that a definition is made of.
SAME_VALUE = WRAPPERS | {"instantiation_expression"}
PLAIN_NAMES = frozenset(
    {
        "identifier",
        "property_identifier",
        "private_property_identifier",
        "shorthand_property_identifier",
        "type_identifier",
    },
)
_NO_TYPE = frozenset({"null", "undefined"})

# Names in longer chains, and types in more brackets, are not explained.
MAX_STEPS = 32

# ``\x41``, ``\u0041``, ``\u{41}``, an escaped line end or any one character.
_ESCAPE = re.compile(
    r"\\(?:x([0-9a-fA-F]{2})|u([0-9a-fA-F]{4})|u\{([0-9a-fA-F]+)\}"
    r"|(\r\n|[\s\S]))",
)
_ESCAPED_CHARACTERS = {
    "b": "\b",
    "f": "\f",
    "n": "\n",
    "r": "\r",
    "t": "\t",
    "v": "\v",
    "0": "\0",
    "\n": "",
    "\r": "",
    "\r\n": "",
    "\u2028": "",
    "\u2029": "",
}


def text_of(
    node: "Node",
) -> str:
    """The node's text; for a string, the text it stands for."""

    text = (node.text or b"").decode("utf-8")

    if node.type in {"string", "template_string"}:
        return _unescaped(text[1:-1])

    return text


def _unescaped(
    text: str,
) -> str:
    if "\\" not in text:
        return text

    def character(match: re.Match[str]) -> str:
        digits = match[1] or match[2] or match[3]

        if digits is None:
            return _ESCAPED_CHARACTERS.get(match[4], match[4])

        code = int(digits, 16)

        return chr(code) if code <= 0x10FFFF else match[0]

    # Two escapes can stand for one character; half of one is replaced.
    return (
        _ESCAPE.sub(character, text)
        .encode("utf-16-le", errors="surrogatepass")
        .decode("utf-16-le", errors="replace")
    )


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
    """The text a string stands for; None with ``${}`` in it."""

    if node.type != "string" and (
        node.type != "template_string"
        or any(
            part.type == "template_substitution"
            for part in node.named_children
        )
    ):
        return None

    return text_of(node)


def fixed_name(
    node: "Node | None",
) -> str | None:
    """A fixed member name; None for ``[computed]`` and numbers."""

    if node is None or node.type not in {*PLAIN_NAMES, "string"}:
        return None

    return text_of(node)


def unwrapped(
    node: "Node",
) -> "Node":
    """The value inside parentheses, ``as T``, ``<T>`` and the like."""

    while node.type in WRAPPERS:
        inner = value_inside(node)

        if inner is None:
            break

        node = inner

    return node


def split_chain(
    node: "Node",
) -> "tuple[Node | None, str | None]":
    """``a.b`` is a and "b"."""

    left = node.child_by_field_name("object")

    if left is None:
        left = node.child_by_field_name("module")

    index = node.child_by_field_name("index")

    if index is not None:
        # ``a[b]`` says nothing, unlike ``a["b"]``.
        return left, fixed_string(index)

    return left, fixed_name(member_name(node))


def member_name(
    chain: "Node",
) -> "Node | None":
    """The b of ``a.b``.

    It is the last part. The parser's own answer for the field
    "property" of ``typeof a.b.c`` is b.
    """

    last = chain.named_child(chain.named_child_count - 1)

    return last if chain.named_child_count > 1 else None


def reference_path(
    node: "Node",
) -> tuple[str, ...] | None:
    """The names of ``a.b.c``; None for anything else."""

    names: list[str] = []

    for _ in range(MAX_STEPS):
        node = unwrapped(node)

        if node.type in {"identifier", "this"}:
            return text_of(node), *reversed(names)

        if node.type not in {"member_expression", "subscript_expression"}:
            break

        left, name = split_chain(node)

        if left is None or name is None:
            break

        names.append(name)
        node = left

    return None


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

    while value.type in WRAPPERS:
        stated = cast_type(value) if value.type in CASTS else None

        if stated is not None:
            return stated, None

        inner = value_inside(value)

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
        if node.type in {
            "type_identifier",
            "nested_type_identifier",
            # import("m").Type
            "member_expression",
        }:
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
    """The names a pattern binds, in order, and the defaults and keys in it."""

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
            stack.extend(reversed(node.named_children))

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

        if place is None:
            continue

        if place.type == "shorthand_property_identifier_pattern":
            yield text_of(place), place

        elif part.type == "pair_pattern":
            key = part.child_by_field_name("key")
            name = fixed_name(key)

            if key is not None and name is not None:
                yield name, key
