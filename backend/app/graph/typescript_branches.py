"""What the walk does at conditions: ``if (a instanceof B)``."""

from collections.abc import Mapping
from dataclasses import replace
from typing import TYPE_CHECKING

from app.graph.typescript_nodes import has_word, parts_of, reference_path
from app.graph.typescript_scopes import Scope
from app.graph.typescript_walk import Place, Walk

if TYPE_CHECKING:
    from tree_sitter import Node

    from app.graph.typescript_walk import Handler


def _binary(
    walk: Walk,
    node: "Node",
    place: Place,
) -> None:
    """After ``a instanceof B``, a is no longer what its type says."""

    left = node.child_by_field_name("left")

    if left is not None and has_word(node, "instanceof"):
        path = reference_path(left)

        if path is not None:
            place.scope.narrow(path)

    walk.visit(node.named_children, place)


def _branches(
    walk: Walk,
    node: "Node",
    place: Place,
) -> None:
    """What a condition says of an object counts for its branches.

    It also counts for the code that follows, if one of them leaves.
    """

    place = replace(place, is_top=False)
    inner = replace(place, scope=Scope(place.scope))
    condition = node.child_by_field_name("condition")

    if condition is not None:
        goes_on = _counts_afterwards(node, condition)
        walk.visit([condition], place if goes_on else inner)

    walk.visit(
        [
            child
            for child in node.named_children
            if condition is None or child.id != condition.id
        ],
        inner,
    )


def _counts_afterwards(
    node: "Node",
    condition: "Node",
) -> bool:
    if node.type == "ternary_expression":
        return False

    if node.type == "if_statement":
        if _leaves(node.child_by_field_name("alternative")):
            return True

        if not _leaves(node.child_by_field_name("consequence")):
            return False

    # ``if (!(a instanceof B)) return``. A loop ends when it is false.
    return b"!" in (condition.text or b"")


def _leaves(
    branch: "Node | None",
) -> bool:
    """Whether a branch ends with ``return`` or the like."""

    while branch is not None and branch.type in {
        "else_clause",
        "statement_block",
    }:
        branch = next(iter(parts_of(branch)[-1:]), None)

    return branch is not None and branch.type in {
        "return_statement",
        "throw_statement",
        "break_statement",
        "continue_statement",
    }


BRANCHES: "Mapping[str, Handler]" = {
    "binary_expression": _binary,
    "if_statement": _branches,
    "ternary_expression": _branches,
    "while_statement": _branches,
    "do_statement": _branches,
}
