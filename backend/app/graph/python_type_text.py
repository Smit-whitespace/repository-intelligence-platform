"""A type as it is written in Python, in one form for each type.

It is only good for telling whether two signatures state the same type.
Standard library only.

Known limit: names are not followed and nothing is worked out, so these
count as two types: ``Foo`` and ``models.Foo``, ``Any`` and
``typing.Any``, ``List[X]`` and ``list[X]``, ``Annotated[X, ...]`` and
``X``, and a ``Literal`` with its values in another order.
"""

import ast
from collections.abc import Callable, Iterable

from app.graph.python_nodes import last_name, string_in
from app.graph.syntax import Unreadable

_Parse = Callable[[str], ast.Module]


def type_text(
    annotation: ast.expr | None,
    parse: _Parse,
) -> str:
    """``: Foo``, or "" if no type is stated or it can't be written.

    ``"Foo"`` is ``Foo``, and ``Optional[Foo]`` is ``Foo | None``.
    ``parse`` reads what is in a string.
    """

    if annotation is None:
        return ""

    try:
        return f": {_text(annotation, parse)}"

    # Too deep, a number too long for Python to write, and so on. A file
    # that can be read is never given up because of a type.
    except Exception:
        return ""


def _text(
    node: ast.expr,
    parse: _Parse,
) -> str:
    if isinstance(node, ast.Name):
        return node.id

    written = string_in(node)

    if written is not None:
        inner = _expression_in(written, parse)

        return repr(written) if inner is None else _text(inner, parse)

    if isinstance(node, (ast.Tuple, ast.List)):
        items = _joined(node.elts, parse)

        return f"[{items}]" if isinstance(node, ast.List) else items

    if isinstance(node, ast.Starred):
        return f"*{_text(node.value, parse)}"

    if _members(node) is not None:
        return _either(node, parse)

    if isinstance(node, ast.Subscript):
        return _subscript_text(node, parse)

    return ast.unparse(node)


def _subscript_text(
    node: ast.Subscript,
    parse: _Parse,
) -> str:
    name = last_name(node.value)
    items = _items(node)

    # Strings in these are values, not types.
    if name == "Literal":
        return ast.unparse(node)

    if name == "Annotated" and items:
        text = ", ".join(
            [_text(items[0], parse), *map(ast.unparse, items[1:])],
        )

    else:
        text = _joined(items, parse)

    return f"{ast.unparse(node.value)}[{text}]"


def _either(
    union: ast.expr,
    parse: _Parse,
) -> str:
    """``A | B``, in whatever order and way it was written."""

    found: set[str] = set()
    waiting = [union]

    while waiting:
        node = waiting.pop()
        written = string_in(node)
        inner = None if written is None else _expression_in(written, parse)
        members = _members(node) if inner is None else [inner]

        if members is None:
            found.add(_text(node, parse))

        else:
            waiting += members

    return " | ".join(sorted(found))


def _members(
    node: ast.expr,
) -> list[ast.expr] | None:
    """What a union is made of; None if this is none."""

    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.BitOr):
        return [node.left, node.right]

    if isinstance(node, ast.Subscript):
        name = last_name(node.value)

        if name == "Optional":
            return [node.slice, ast.Constant(None)]

        if name == "Union":
            return _items(node)

    return None


def _items(
    node: ast.Subscript,
) -> list[ast.expr]:
    inside = node.slice

    return inside.elts if isinstance(inside, ast.Tuple) else [inside]


def _joined(
    nodes: Iterable[ast.expr],
    parse: _Parse,
) -> str:
    return ", ".join(_text(node, parse) for node in nodes)


def _expression_in(
    text: str,
    parse: _Parse,
) -> ast.expr | None:
    """What a type written as a string says; None if it is no type."""

    try:
        # A type in a string may go over several lines.
        body = parse(f"({text}\n)").body

    except Unreadable:
        return None

    if len(body) == 1 and isinstance(body[0], ast.Expr):
        return body[0].value

    return None
