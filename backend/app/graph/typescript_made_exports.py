"""Whether a file exports in a way that its text does not show.

``module.exports = …``, ``exports.x = …`` and TypeScript's ``export =``
can give a file any name, so nobody can say what it lacks. In a function
or file that declares a variable ``exports`` of its own, that word means
the variable. The commit hook loads this file; ``tree_sitter`` is only
named for the type checker.

Known limit: a variable in a block counts for the whole function.
"""

import re
from collections.abc import Iterator
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from app.graph.typescript_nodes import (
    FUNCTIONS,
    parts_of,
    reference_path,
    split_pattern,
    text_of,
)

if TYPE_CHECKING:
    from tree_sitter import Node

# Few files say this, and only those are looked at closely.
_HINT = re.compile(rb"\bexports\b|\bexport\s*=")

_MEMBERS = frozenset({"member_expression", "subscript_expression"})
_NAMING_IMPORTS = frozenset(
    {"import_clause", "namespace_import", "import_specifier"},
)
# With the exports first, these give them more.
_FILLING = frozenset(
    ("Object", name)
    for name in ("assign", "defineProperties", "defineProperty")
)


@dataclass(eq=False)
class _Scope:
    """The file or a function, with the variables it declares."""

    outer: "_Scope | None" = None
    names: set[str] = field(default_factory=set)

    def declares(
        self,
        name: str,
    ) -> bool:
        scope: _Scope | None = self

        while scope is not None:
            if name in scope.names:
                return True

            scope = scope.outer

        return False


def makes_exports(
    root: "Node",
) -> bool:
    if not _HINT.search(root.text or b""):
        return False

    # Where something is put in ``exports`` or ``module.exports``, with the
    # first of its names. What it means is known only at the end.
    found: list[tuple[str, _Scope]] = []
    stack = [(root, _Scope())]

    while stack:
        node, scope = stack.pop()

        if node.type == "ambient_declaration":
            # ``declare const module: any`` is about the real one.
            continue

        if node.type == "export_statement" and any(
            child.type == "=" for child in node.children
        ):
            return True

        name = _filled(node)

        if name is not None:
            found.append((name, scope))

        scope = _entered(node, scope)
        stack.extend((child, scope) for child in node.named_children)

    return any(not scope.declares(name) for name, scope in found)


def _entered(
    node: "Node",
    scope: _Scope,
) -> _Scope:
    """The scope inside a node; notes what the node declares."""

    if node.type in FUNCTIONS or node.type == "method_definition":
        name = node.child_by_field_name("name")

        if name is not None and node.type.endswith("_declaration"):
            scope.names.add(text_of(name))

        scope = _Scope(scope)

    scope.names.update(
        text_of(name)
        for pattern in _declared(node)
        for name in split_pattern(pattern)[0]
    )

    return scope


def _declared(
    node: "Node",
) -> "Iterator[Node]":
    """The names or patterns that a node declares."""

    if node.type == "variable_declarator":
        value = node.child_by_field_name("value")

        # ``const exports = module.exports`` is another name for the same.
        if value is not None and _root_of(value) is not None:
            return

        field_name = "name"

    elif node.type in {"required_parameter", "optional_parameter"}:
        field_name = "pattern"

    elif node.type in {"arrow_function", "catch_clause"}:
        field_name = "parameter"

    elif node.type == "for_in_statement":
        if node.child_by_field_name("kind") is None:
            return

        field_name = "left"

    elif node.type in _NAMING_IMPORTS:
        # The last one: ``a as b``. An import clause can also hold others.
        for part in parts_of(node)[-1:]:
            if part.type == "identifier":
                yield part

        if node.type == "import_clause":
            yield from (
                part for part in parts_of(node)[:1] if part.type == "identifier"
            )

        return

    else:
        return

    pattern = node.child_by_field_name(field_name)

    if pattern is not None:
        yield pattern


def _filled(
    node: "Node",
) -> str | None:
    """``exports`` or ``module`` if the node puts something in the exports."""

    if node.type == "assignment_expression":
        target = node.child_by_field_name("left")

        return None if target is None else _root_of(target)

    if node.type != "call_expression":
        return None

    function = node.child_by_field_name("function")
    arguments = node.child_by_field_name("arguments")

    if (
        function is None
        or arguments is None
        or function.type != "member_expression"
        or reference_path(function) not in _FILLING
    ):
        return None

    parts = parts_of(arguments)

    return _exports_in(parts[0]) if parts else None


def _exports_in(
    node: "Node",
) -> str | None:
    """The first name of ``exports`` or ``module.exports``, else None."""

    if node.type not in {"identifier", "member_expression"}:
        return None

    path = reference_path(node)

    return path[0] if path in {("exports",), ("module", "exports")} else None


def _root_of(
    node: "Node",
) -> str | None:
    """The same for anything of it too: ``exports.a.b``"""

    current: Node | None = node

    while current is not None:
        name = _exports_in(current)

        if name is not None:
            return name

        current = (
            current.child_by_field_name("object")
            if current.type in _MEMBERS
            else None
        )

    return None
