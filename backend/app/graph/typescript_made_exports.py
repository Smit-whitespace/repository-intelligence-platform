"""Whether a file exports in a way that its text does not show.

``module.exports = …``, ``exports.x = …`` and TypeScript's ``export =``
can give a file any name, so nobody can say what it lacks. The commit
hook loads this file; ``tree_sitter`` is only named for the type checker.
"""

import re
from typing import TYPE_CHECKING

from app.graph.typescript_nodes import text_of

if TYPE_CHECKING:
    from tree_sitter import Node

# Few files say this, and only those are looked at closely.
_HINT = re.compile(rb"\bexports\b|\bexport\s*=")

_MEMBERS = frozenset({"member_expression", "subscript_expression"})


def makes_exports(
    root: "Node",
) -> bool:
    if not _HINT.search(root.text or b""):
        return False

    stack = [root]

    while stack:
        node = stack.pop()

        if node.type == "export_statement":
            if any(child.type == "=" for child in node.children):
                return True

        elif node.type == "assignment_expression":
            target = node.child_by_field_name("left")

            if target is not None and _is_in_exports(target):
                return True

        elif node.type == "arguments" and any(
            map(_is_exports, node.named_children),
        ):
            # ``Object.defineProperty(exports, "x", …)``
            return True

        stack.extend(node.named_children)

    return False


def _is_exports(
    node: "Node",
) -> bool:
    """``exports`` or ``module.exports``"""

    if node.type == "identifier":
        return text_of(node) == "exports"

    if node.type != "member_expression":
        return False

    owner = node.child_by_field_name("object")
    member = node.child_by_field_name("property")

    return (
        owner is not None
        and member is not None
        and owner.type == "identifier"
        and text_of(owner) == "module"
        and text_of(member) == "exports"
    )


def _is_in_exports(
    node: "Node",
) -> bool:
    """``exports`` itself, or anything of it: ``exports.a.b``"""

    current: Node | None = node

    while current is not None:
        if _is_exports(current):
            return True

        current = (
            current.child_by_field_name("object")
            if current.type in _MEMBERS
            else None
        )

    return False
