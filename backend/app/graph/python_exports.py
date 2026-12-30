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
    """``__all__`` after some of the statements of a file."""

    names: list[str] = field(default_factory=list)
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
            names = list(current.names)

            # It takes out one, though the list may have it twice.
            if name in names:
                names.remove(name)

            return _List(names, current.is_complete)

    return None


def _after_unsure(
    statement: ast.stmt,
    current: _List | None,
) -> _List | None:
    """The list after a statement that may or may not change it."""

    changes = set(_changes(statement))

    if not changes:
        return current

    names = current.names if current is not None else []

    return _List([] if "taken" in changes else names, is_complete=False)


def _changes(
    statement: ast.stmt,
) -> Iterator[str]:
    """How a statement may change the list: "added" or "taken"."""

    for node in ast.walk(statement):
        if isinstance(node, ast.AugAssign):
            if _is_list(node.target):
                yield "added" if isinstance(node.op, ast.Add) else "taken"

        elif isinstance(node, ast.Attribute):
            if _is_list(node.value):
                if node.attr in _ADDING:
                    yield "added"

                elif node.attr in _TAKING:
                    yield "taken"

        elif isinstance(node, ast.Subscript):
            if _is_list(node.value) and not isinstance(node.ctx, ast.Load):
                yield "taken"

        elif isinstance(node, ast.alias):
            if (node.asname or node.name) == _NAME:
                yield "taken"

        elif isinstance(node, (ast.Assign, ast.For, ast.Delete)):
            targets = (
                [node.target] if isinstance(node, ast.For) else node.targets
            )

            if any(
                _is_list(item)
                for target in targets
                for item in ast.walk(target)
                if isinstance(getattr(item, "ctx", None), (ast.Store, ast.Del))
            ):
                yield "taken"

        elif isinstance(node, (ast.AnnAssign, ast.NamedExpr)):
            if node.value is not None and _is_list(node.target):
                yield "taken"


def _written(
    node: ast.expr,
    current: _List | None,
) -> _List:
    """What an expression puts in the list, as far as it is written out."""

    if isinstance(node, (ast.List, ast.Tuple)):
        return _items(node.elts)

    if _is_list(node) and current is not None:
        return current

    if isinstance(node, ast.BinOp):
        found: _List | None = _List()

        for operand in operands_of(node):
            found = _joined(found, _written(operand, current))

        if found is not None and _only_adds(node):
            return found

    return _List(is_complete=False)


def _items(
    nodes: list[ast.expr],
) -> _List:
    names = [string_in(item) for item in nodes]

    return _List(
        [name for name in names if name is not None],
        is_complete=None not in names,
    )


def _joined(
    one: _List | None,
    other: _List,
) -> _List:
    if one is None:
        # It starts in another file.
        one = _List(is_complete=False)

    return _List(
        [*one.names, *other.names],
        one.is_complete and other.is_complete,
    )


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
