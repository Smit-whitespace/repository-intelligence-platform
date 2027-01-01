"""Names that a Python file makes when it runs.

``globals()["count"] = f`` and ``setattr(sys.modules[__name__], …)`` give
a module names, and so can ``exec``. If the text says which, those are
known. Otherwise nobody can say what the module lacks. Standard library
only: the commit hook loads this file.

Known limits:

- A function that is handed ``globals()`` may write to it, which is not
  seen.
- A variable that an import or a definition gives a new meaning is still
  taken for what was put in it.
"""

import ast
from collections.abc import Iterator, Sequence
from dataclasses import dataclass, field
from typing import Literal

from app.graph.python_nodes import last_name

_NAMESPACES = frozenset({"globals", "vars", "locals"})

_FUNCTIONS = (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)

# The module itself, or the dictionary with its names.
_Kind = Literal["module", "names"]


@dataclass(frozen=True)
class MadeNames:
    """``is_open`` if there can be others than ``names``."""

    names: frozenset[str] = frozenset()
    is_open: bool = False


_NONE = MadeNames()
_ANY = MadeNames(is_open=True)


def made_names(
    tree: ast.Module,
    nodes: Sequence[ast.AST],
) -> MadeNames:
    """``nodes`` are at least the calls and subscripts of ``tree``."""

    return _Search(tree).made() if any(map(_is_hint, nodes)) else _NONE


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


@dataclass(eq=False)
class _Scope:
    """The file, a class or a function, with its variables."""

    outer: "_Scope | None" = None
    is_class: bool = False
    # What a variable stands for; None for anything else.
    variables: dict[str, _Kind | None] = field(default_factory=dict)
    # Those of ``global x``.
    of_module: set[str] = field(default_factory=set)

    def holder(
        self,
        name: str,
    ) -> "_Scope":
        """The scope in which an assignment here puts a variable."""

        scope = self

        while name in self.of_module and scope.outer is not None:
            scope = scope.outer

        return scope

    def kind(
        self,
        name: str,
    ) -> _Kind | None:
        scope: _Scope | None = self

        while scope is not None:
            # A method does not see the variables of its class.
            if name in scope.variables and (
                scope is self or not scope.is_class
            ):
                return scope.variables[name]

            scope = scope.outer

        return None


class _Search:
    def __init__(
        self,
        tree: ast.Module,
    ) -> None:
        self._nodes = list(_with_scopes(tree))

        for node, scope in self._nodes:
            if isinstance(node, ast.Global):
                scope.of_module.update(node.names)

            elif isinstance(node, (ast.Assign, ast.AnnAssign, ast.NamedExpr)):
                self._note(node, scope)

            elif isinstance(node, ast.arg):
                scope.variables.setdefault(node.arg, None)

            elif isinstance(node, ast.Name) and isinstance(
                node.ctx,
                ast.Store,
            ):
                scope.holder(node.id).variables.setdefault(node.id, None)

    def _note(
        self,
        node: ast.Assign | ast.AnnAssign | ast.NamedExpr,
        scope: _Scope,
    ) -> None:
        kind = self._kind(node.value, scope)
        targets = (
            node.targets if isinstance(node, ast.Assign) else [node.target]
        )

        if kind is not None:
            for target in targets:
                if isinstance(target, ast.Name):
                    scope.holder(target.id).variables[target.id] = kind

    def made(self) -> MadeNames:
        names: set[str] = set()

        for item in self._nodes:
            made = self._made_by(*item)

            if made.is_open:
                return made

            names |= made.names

        return MadeNames(frozenset(names))

    def _made_by(
        self,
        node: ast.AST,
        scope: _Scope,
    ) -> MadeNames:
        if isinstance(node, ast.Subscript) and isinstance(node.ctx, ast.Store):
            if _is_this_module(node):
                return _ANY

            if self._kind(node.value, scope) == "names":
                return _named(node.slice)

        elif isinstance(node, ast.Attribute) and isinstance(
            node.ctx,
            ast.Store,
        ):
            if self._kind(node.value, scope) == "module":
                return MadeNames(frozenset({node.attr}))

        elif isinstance(node, ast.AugAssign):
            if self._kind(node.target, scope) == "names":
                return _keys_of(node.value)

        elif isinstance(node, ast.Call):
            return self._made_by_call(node, scope)

        return _NONE

    def _made_by_call(
        self,
        call: ast.Call,
        scope: _Scope,
    ) -> MadeNames:
        function = call.func
        arguments = call.args

        if isinstance(function, ast.Attribute):
            if self._kind(function.value, scope) != "names":
                return _NONE

            if function.attr == "update":
                return _updated(call)

            if function.attr in {"setdefault", "__setitem__"}:
                return _named(arguments[0] if arguments else None)

        elif isinstance(function, ast.Name) and arguments:
            if function.id == "setattr":
                if self._kind(arguments[0], scope) == "module":
                    return _named(arguments[1] if len(arguments) > 1 else None)

            elif function.id == "exec" and (
                scope.outer is None
                if len(arguments) == 1
                else self._kind(arguments[1], scope) == "names"
            ):
                return _ANY

        return _NONE

    def _kind(
        self,
        node: ast.expr | None,
        scope: _Scope,
    ) -> _Kind | None:
        if node is not None and self._is_module(node, scope):
            return "module"

        if isinstance(node, ast.Name):
            return scope.kind(node.id)

        if isinstance(node, ast.Attribute):
            return (
                "names"
                if node.attr == "__dict__"
                and self._is_module(node.value, scope)
                else None
            )

        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id in _NAMESPACES
        ):
            if node.args:
                is_ours = self._is_module(node.args[0], scope)

            else:
                is_ours = scope.outer is None or node.func.id == "globals"

            return "names" if is_ours else None

        return None

    @staticmethod
    def _is_module(
        node: ast.expr,
        scope: _Scope,
    ) -> bool:
        """Nothing longer than a name can be the module."""

        return _is_this_module(node) or (
            isinstance(node, ast.Name) and scope.kind(node.id) == "module"
        )


def _named(
    key: ast.expr | None,
) -> MadeNames:
    if isinstance(key, ast.Constant) and isinstance(key.value, str):
        return MadeNames(frozenset({key.value}))

    return _ANY


def _updated(
    call: ast.Call,
) -> MadeNames:
    """``names.update({"a": 1}, b=2)``"""

    parts = [_keys_of(argument) for argument in call.args]
    keywords = [keyword.arg for keyword in call.keywords]

    return MadeNames(
        frozenset(filter(None, keywords)).union(
            *(part.names for part in parts),
        ),
        # ``**more`` has no name.
        None in keywords or any(part.is_open for part in parts),
    )


def _keys_of(
    value: ast.expr,
) -> MadeNames:
    if not isinstance(value, ast.Dict):
        return _ANY

    parts = [_named(key) for key in value.keys]

    return MadeNames(
        frozenset().union(*(part.names for part in parts)),
        any(part.is_open for part in parts),
    )


def _with_scopes(
    tree: ast.Module,
) -> Iterator[tuple[ast.AST, _Scope]]:
    stack: list[tuple[ast.AST, _Scope]] = [(tree, _Scope())]

    while stack:
        node, scope = stack.pop()

        yield node, scope

        if isinstance(node, (*_FUNCTIONS, ast.ClassDef)):
            scope = _Scope(scope, isinstance(node, ast.ClassDef))

        # In the order of the text, for the variables.
        stack.extend(
            (child, scope)
            for child in reversed(list(ast.iter_child_nodes(node)))
        )
