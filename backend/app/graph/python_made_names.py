"""Whether a Python file makes names that its text does not show.

``globals()["count"] = f``, ``setattr(sys.modules[__name__], …)`` or
``exec`` can give a module any name, so nobody can say what it lacks.
Standard library only: the commit hook loads this file.

Known limit: a function that is handed ``globals()`` may write to it,
which is not seen.
"""

import ast
from collections.abc import Iterator, Sequence
from typing import Literal

from app.graph.python_nodes import last_name

_NAMESPACES = frozenset({"globals", "vars", "locals"})
_ADDING = frozenset({"update", "setdefault", "__setitem__"})

_SCOPES = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)

# The module itself, or the dictionary with its names.
_Kind = Literal["module", "names"]


def makes_names(
    tree: ast.Module,
    nodes: Sequence[ast.AST],
) -> bool:
    """``nodes`` are at least the calls and subscripts of ``tree``."""

    return any(map(_is_hint, nodes)) and _Search(tree).finds_one()


def _is_hint(
    node: ast.AST,
) -> bool:
    """Few files have one, and only those are looked at closely."""

    if isinstance(node, ast.Call):
        return isinstance(node.func, ast.Name) and (
            node.func.id in _NAMESPACES or node.func.id == "exec"
        )

    return _is_this_module(node)


def _is_this_module(
    node: ast.AST,
) -> bool:
    """``sys.modules[__name__]``"""

    return (
        isinstance(node, ast.Subscript)
        and last_name(node.value) == "modules"
        and isinstance(node.slice, ast.Name)
        and node.slice.id == "__name__"
    )


class _Search:
    def __init__(
        self,
        tree: ast.Module,
    ) -> None:
        # With each node: whether it is at the top level of the file,
        # where ``vars()`` and ``exec`` mean the names of the module.
        self._nodes = list(_with_level(tree))
        # Variables that stand for one of the two.
        self._variables: dict[str, _Kind] = {}

        for node, is_top in self._nodes:
            if isinstance(node, (ast.Assign, ast.AnnAssign, ast.NamedExpr)):
                kind = self._kind(node.value, is_top)
                targets = (
                    node.targets
                    if isinstance(node, ast.Assign)
                    else [node.target]
                )

                if kind is not None:
                    self._variables.update(
                        (target.id, kind)
                        for target in targets
                        if isinstance(target, ast.Name)
                    )

    def finds_one(self) -> bool:
        return any(self._makes_one(*item) for item in self._nodes)

    def _makes_one(
        self,
        node: ast.AST,
        is_top: bool,
    ) -> bool:
        if isinstance(node, ast.Subscript) and isinstance(node.ctx, ast.Store):
            return (
                _is_this_module(node)
                or self._kind(node.value, is_top) == "names"
            )

        if isinstance(node, ast.Attribute) and isinstance(node.ctx, ast.Store):
            return self._kind(node.value, is_top) == "module"

        if isinstance(node, ast.AugAssign):
            return self._kind(node.target, is_top) == "names"

        return isinstance(node, ast.Call) and self._is_adding(node, is_top)

    def _is_adding(
        self,
        call: ast.Call,
        is_top: bool,
    ) -> bool:
        function = call.func

        if isinstance(function, ast.Attribute):
            return (
                function.attr in _ADDING
                and self._kind(function.value, is_top) == "names"
            )

        if not isinstance(function, ast.Name):
            return False

        if function.id == "setattr":
            return bool(call.args) and (
                self._kind(call.args[0], is_top) == "module"
            )

        if function.id != "exec":
            return False

        if len(call.args) == 1:
            return is_top

        return len(call.args) > 1 and (
            self._kind(call.args[1], is_top) == "names"
        )

    def _kind(
        self,
        node: ast.expr | None,
        is_top: bool,
    ) -> _Kind | None:
        if node is None:
            return None

        if _is_this_module(node):
            return "module"

        if isinstance(node, ast.Name):
            return self._variables.get(node.id)

        if isinstance(node, ast.Attribute):
            return (
                "names"
                if node.attr == "__dict__"
                and self._kind(node.value, is_top) == "module"
                else None
            )

        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id in _NAMESPACES
        ):
            if node.args:
                is_ours = self._kind(node.args[0], is_top) == "module"

            else:
                is_ours = is_top or node.func.id == "globals"

            return "names" if is_ours else None

        return None


def _with_level(
    tree: ast.Module,
) -> Iterator[tuple[ast.AST, bool]]:
    stack: list[tuple[ast.AST, bool]] = [(tree, True)]

    while stack:
        node, is_top = stack.pop()

        yield node, is_top

        is_inside_top = is_top and not isinstance(node, _SCOPES)
        # In the order of the text, for the variables.
        stack.extend(
            (child, is_inside_top)
            for child in reversed(list(ast.iter_child_nodes(node)))
        )
