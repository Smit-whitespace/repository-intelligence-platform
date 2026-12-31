"""What ``from file import *`` gives: the names in ``__all__``.

The file is read, never run, so only what is written out at its top is
certain. Standard library only.
"""

import ast
from collections.abc import Iterator
from dataclasses import dataclass, field

from app.graph.python_nodes import operands_of, string_in

_NAME = "__all__"

# Methods of a list that put something in it, and that take something out.
_ADDING = frozenset({"append", "extend", "insert"})
_TAKING = frozenset({"clear", "pop", "remove"})

_LATER = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)


@dataclass(frozen=True, slots=True)
class Exported:
    """The names that are surely in ``__all__``."""

    names: frozenset[str]
    # False if it may have others, which the text does not show.
    is_complete: bool


@dataclass(slots=True)
class _List:
    """``__all__`` after some of the statements of a file.

    A change is made in place: a file may have thousands of them.
    """

    # How often each name is written.
    names: dict[str, int] = field(default_factory=dict)
    is_complete: bool = True


def exported_names(
    tree: ast.Module,
) -> Exported | None:
    """What a file says it exports; None if it has no ``__all__``."""

    current: _List | None = None
    # A function may be called at any time, so after everything else.
    later: list[ast.stmt] = []

    for statement in tree.body:
        if isinstance(statement, _LATER):
            later.append(statement)

        else:
            current = _after(statement, current)

    for statement in later:
        current = _after_unsure(statement, current)

    if current is None:
        return None

    return Exported(frozenset(current.names), current.is_complete)


def _after(
    statement: ast.stmt,
    current: _List | None,
) -> _List | None:
    """The list after a statement at the top of the file."""

    if isinstance(statement, (ast.Assign, ast.AnnAssign)):
        targets = (
            statement.targets
            if isinstance(statement, ast.Assign)
            else [statement.target]
        )

        if any(map(_is_list, targets)):
            # ``__all__: list[str]`` alone gives it nothing.
            return (
                current
                if statement.value is None
                else _written(statement.value, current)
            )

    if (
        isinstance(statement, ast.AugAssign)
        and isinstance(statement.op, ast.Add)
        and _is_list(statement.target)
    ):
        return _joined(current, _written(statement.value, current))

    if isinstance(statement, ast.Expr):
        changed = _after_call(statement.value, current)

        if changed is not None:
            return changed

    return _after_unsure(statement, current)


def _after_call(
    node: ast.expr,
    current: _List | None,
) -> _List | None:
    """The list after ``__all__.append("x")``; None for any other call."""

    if (
        not isinstance(node, ast.Call)
        or not isinstance(node.func, ast.Attribute)
        or not _is_list(node.func.value)
        or node.keywords
    ):
        return None

    method = node.func.attr
    arguments = node.args

    if method == "extend" and len(arguments) == 1:
        return _joined(current, _written(arguments[0], current))

    if (method == "append" and len(arguments) == 1) or (
        method == "insert" and len(arguments) == 2
    ):
        return _joined(current, _items([arguments[-1]]))

    if method == "remove" and len(arguments) == 1 and current is not None:
        name = string_in(arguments[0])

        if name is not None:
            # It takes out one, though the list may have it twice.
            if current.names.get(name, 0) > 1:
                current.names[name] -= 1

            else:
                current.names.pop(name, None)

            return current

    return None


def _after_unsure(
    statement: ast.stmt,
    current: _List | None,
) -> _List | None:
    """The list after a statement that may or may not change it."""

    changes = set(_changes(statement))

    if not changes:
        return current

    if current is None or "taken" in changes:
        return _List(is_complete=False)

    current.is_complete = False

    return current


def _changes(
    statement: ast.stmt,
) -> Iterator[str]:
    """How a statement may change the list: "added" or "taken".

    Giving the name to anything else may take every name out.
    """

    # Targets that say less than a new value: a node comes before what
    # is in it.
    settled: set[ast.expr] = set()

    for node in ast.walk(statement):
        if isinstance(node, ast.AugAssign):
            if _is_list(node.target) and isinstance(node.op, ast.Add):
                settled.add(node.target)

                yield "added"

        elif isinstance(node, ast.AnnAssign):
            if node.value is None:
                settled.add(node.target)

        elif isinstance(node, ast.Name):
            if (
                _is_list(node)
                and not isinstance(node.ctx, ast.Load)
                and node not in settled
            ):
                yield "taken"

        elif isinstance(node, ast.Attribute):
            if _is_list(node.value):
                if node.attr in _ADDING:
                    yield "added"

                elif node.attr in _TAKING:
                    yield "taken"

        elif isinstance(node, ast.Subscript):
            if _is_list(node.value) and not isinstance(node.ctx, ast.Load):
                yield "taken"

        elif _name_given_by(node) == _NAME:
            yield "taken"


def _name_given_by(
    node: ast.AST,
) -> str | None:
    """The name a node binds that is no ``Name`` in the tree."""

    if isinstance(node, ast.alias):
        # ``import a.b`` binds ``a``.
        return node.asname or node.name.partition(".")[0]

    if isinstance(node, ast.MatchMapping):
        return node.rest

    if isinstance(
        node,
        (*_LATER, ast.ExceptHandler, ast.MatchAs, ast.MatchStar),
    ):
        return node.name

    return None


def _written(
    node: ast.expr,
    current: _List | None,
) -> _List:
    """What an expression puts in the list, as far as it is written out."""

    if isinstance(node, (ast.List, ast.Tuple)):
        return _items(node.elts)

    if _is_list(node) and current is not None:
        return current

    if isinstance(node, ast.BinOp) and _only_adds(node):
        found = _List()

        for operand in operands_of(node):
            found = _joined(found, _written(operand, current))

        return found

    return _List(is_complete=False)


def _items(
    nodes: list[ast.expr],
) -> _List:
    found = _List()

    for item in nodes:
        name = string_in(item)

        if name is None:
            found.is_complete = False

        else:
            found.names[name] = found.names.get(name, 0) + 1

    return found


def _joined(
    one: _List | None,
    other: _List,
) -> _List:
    """Both lists as one, which takes the place of the longer one."""

    if one is None:
        # It starts in another file.
        one = _List(is_complete=False)

    if one is other:
        # Added to itself. That gives no new name, and the counts would
        # double each time.
        one.is_complete = False

        return one

    longer, shorter = (
        (one, other)
        if len(one.names) >= len(other.names)
        else (other, one)
    )

    for name, count in shorter.names.items():
        longer.names[name] = longer.names.get(name, 0) + count

    longer.is_complete = longer.is_complete and shorter.is_complete

    return longer


def _only_adds(
    node: ast.expr,
) -> bool:
    """Whether ``a + b + c`` has no other operator."""

    while isinstance(node, ast.BinOp):
        if not isinstance(node.op, ast.Add):
            return False

        node = node.left

    return True


def _is_list(
    node: ast.AST,
) -> bool:
    return isinstance(node, ast.Name) and node.id == _NAME
