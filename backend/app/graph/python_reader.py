"""Read a Python file into definitions, imports and uses of modules.

Python's own ``ast`` does the parsing, so the result is exact for any
syntax this Python can read. Nothing in the file is ever run. Standard
library only: the commit hook loads this file.
"""

import ast
import itertools
import threading
import warnings
from collections.abc import Iterator, Sequence

from app.graph.python_nodes import bound_names, last_name
from app.graph.python_type_text import type_text
from app.graph.syntax import (
    Definition,
    FileSyntax,
    ImportFailure,
    ImportRef,
    Parameter,
    Unreadable,
)

_UNREADABLE_SYNTAX = "syntax this Python cannot read"
_TOO_DEEP = "this file is too deeply nested to read"

_PARSE_LOCK = threading.Lock()

_FUNCTIONS = (ast.FunctionDef, ast.AsyncFunctionDef)
# Which errors, named in a handler, take a failed import.
_TAKES_IMPORT_ERRORS: dict[ImportFailure, frozenset[str]] = {
    "file": frozenset({"ImportError", "ModuleNotFoundError"}),
    "name": frozenset({"ImportError"}),
}
_TAKE_ALL = frozenset({"Exception", "BaseException"})
_LOOKED_AT = (
    ast.AsyncWith,
    ast.Call,
    ast.Global,
    ast.Import,
    ast.ImportFrom,
    ast.Try,
    ast.TryStar,
    ast.With,
)
_SCOPES = (
    ast.FunctionDef,
    ast.AsyncFunctionDef,
    ast.ClassDef,
    ast.Lambda,
    ast.ListComp,
    ast.SetComp,
    ast.DictComp,
    ast.GeneratorExp,
)


def read_python(
    path: str,
    text: str,
) -> FileSyntax:
    """Read one file; raise ``Unreadable`` if it cannot be read."""

    return read_python_tree(
        path,
        parse_python(
            path,
            text,
        ),
    )


def parse_python(
    path: str,
    text: str,
) -> ast.Module:
    """Python's own tree of one file; raise ``Unreadable`` if there is none.

    The one way to parse a project's text: quiet about the warnings its
    code causes, and safe to call from several threads.
    """

    if text.startswith("\ufeff"):
        text = text[1:]

    try:
        # ``catch_warnings`` changes process-wide state, so two threads
        # in it at once can leave the filter behind for good.
        with _PARSE_LOCK, warnings.catch_warnings():
            warnings.simplefilter("ignore")

            return ast.parse(
                text,
                filename=path,
            )

    except (SyntaxError, ValueError):
        raise Unreadable(_UNREADABLE_SYNTAX) from None

    except (RecursionError, MemoryError):
        raise Unreadable(_TOO_DEEP) from None


def read_python_tree(
    path: str,
    tree: ast.Module,
) -> FileSyntax:
    """What ``read_python`` gives, for a tree that is already there."""

    # The walks below keep no depth: a parsed file is always read.
    definitions = _collect_definitions(
        tree.body,
    )

    # One walk for all that looks at every node, since it takes a while.
    nodes = [node for node in ast.walk(tree) if isinstance(node, _LOOKED_AT)]

    imports = _collect_imports(
        nodes,
    )

    uses = _ModuleUses()

    try:
        uses.run(
            tree,
        )

    except RecursionError:
        # Too deep for the scope-aware walk: keep what it found.
        partly_read = True

    else:
        partly_read = False

    return FileSyntax(
        path=path,
        language="python",
        definitions=tuple(definitions),
        imports=imports,
        module_uses=tuple(sorted(uses.found, key=lambda item: item[1])),
        partly_read=partly_read,
        other_names=_other_names(
            tree,
            nodes,
            definitions,
            imports,
        ),
    )


def _other_names(
    tree: ast.Module,
    nodes: Sequence[ast.AST],
    definitions: list[Definition],
    imports: tuple[ImportRef, ...],
) -> frozenset[str]:
    """Names of the module that neither of the other two lists has."""

    known = {
        *(item.qualified_name for item in definitions),
        *(
            item.alias or item.name or item.module.partition(".")[0]
            for item in imports
        ),
    }
    bound = {name for name, _ in bound_names(tree.body)}

    for node in nodes:
        if isinstance(node, ast.Global):
            bound.update(node.names)

    return frozenset(bound - known)


def _blocks(
    node: ast.stmt,
) -> list[list[ast.stmt]]:
    """The statement blocks of an if/try/with statement, else []."""

    if isinstance(node, ast.If):
        return [node.body, node.orelse]

    if isinstance(node, (ast.Try, ast.TryStar)):
        return [
            node.body,
            *(handler.body for handler in node.handlers),
            node.orelse,
            node.finalbody,
        ]

    if isinstance(node, (ast.With, ast.AsyncWith)):
        return [node.body]

    return []


def _collect_definitions(
    body: list[ast.stmt],
) -> list[Definition]:
    """Classes, functions and methods, and values at module level.

    Functions inside functions are skipped. Definitions inside ``if``,
    ``try`` and ``with`` blocks count, because they define names of the
    module or class. Walked with an explicit stack, so a deeply nested
    file costs no recursion.
    """

    definitions: list[Definition] = []

    # (statements still to read, name prefix, inside a class)
    stack: list[tuple[Iterator[ast.stmt], str, bool]] = [
        (iter(body), "", False),
    ]

    while stack:
        nodes, prefix, in_class = stack[-1]

        node = next(nodes, None)

        if node is None:
            stack.pop()

            continue

        blocks = _blocks(node)

        if blocks:
            stack.append(
                (itertools.chain.from_iterable(blocks), prefix, in_class),
            )

        elif isinstance(node, ast.ClassDef):
            definitions.append(_class_definition(node, prefix))
            stack.append((iter(node.body), f"{prefix}{node.name}.", True))

        elif isinstance(node, _FUNCTIONS):
            definitions.append(_function_definition(node, prefix, in_class))

        elif not prefix:
            definitions.extend(
                Definition(
                    name=name,
                    qualified_name=name,
                    kind="value",
                    line=node.lineno,
                    end_line=node.end_lineno or node.lineno,
                    parameters=None,
                )
                for name in _value_names(node)
            )

    return definitions


def _class_definition(
    node: ast.ClassDef,
    prefix: str,
) -> Definition:
    return Definition(
        name=node.name,
        qualified_name=f"{prefix}{node.name}",
        kind="class",
        line=_first_line(node),
        end_line=node.end_lineno or node.lineno,
        parameters=None,
        called_by=_called_by(node),
    )


def _function_definition(
    node: ast.FunctionDef | ast.AsyncFunctionDef,
    prefix: str,
    in_class: bool,
) -> Definition:
    return Definition(
        name=node.name,
        qualified_name=f"{prefix}{node.name}",
        kind="method" if in_class else "function",
        line=_first_line(node),
        end_line=node.end_lineno or node.lineno,
        parameters=_parameters(node, in_class),
        is_async=isinstance(node, ast.AsyncFunctionDef),
        called_by=_called_by(node),
    )


def _value_names(
    node: ast.stmt,
) -> list[str]:
    """Names a module-level assignment or ``type`` statement defines."""

    if isinstance(node, ast.Assign):
        return [
            name
            for target in node.targets
            for name in _assigned_names(target)
        ]

    if isinstance(node, ast.AnnAssign):
        return _assigned_names(node.target)

    if isinstance(node, ast.TypeAlias):
        return _assigned_names(node.name)

    return []


def _assigned_names(
    target: ast.expr,
) -> list[str]:
    """The plain names an assignment target binds, in order."""

    if isinstance(target, ast.Name):
        return [target.id]

    if isinstance(target, (ast.Tuple, ast.List)):
        return [
            name
            for element in target.elts
            for name in _assigned_names(element)
        ]

    if isinstance(target, ast.Starred):
        return _assigned_names(target.value)

    return []


def _first_line(
    node: ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef,
) -> int:
    return min(
        [
            node.lineno,
            *(decorator.lineno for decorator in node.decorator_list),
        ],
    )


def _decorator_name(
    decorator: ast.expr,
) -> str | None:
    """A decorator's last name, called or not: ``a.b(...)`` gives ``b``."""

    if isinstance(decorator, ast.Call):
        decorator = decorator.func

    if isinstance(decorator, ast.Attribute):
        return decorator.attr

    if isinstance(decorator, ast.Name):
        return decorator.id

    return None


def _type_param_name(
    type_param: ast.type_param,
) -> str:
    if isinstance(
        type_param,
        (ast.TypeVar, ast.ParamSpec, ast.TypeVarTuple),
    ):
        return type_param.name

    return ""


def _dotted_name(
    expression: ast.expr,
) -> str | None:
    """``a.b.c`` for a chain of plain names, else None (never code)."""

    parts: list[str] = []

    while isinstance(expression, ast.Attribute):
        parts.append(expression.attr)

        expression = expression.value

    if not isinstance(expression, ast.Name):
        return None

    parts.append(expression.id)

    return ".".join(reversed(parts))


def _called_by(
    node: ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef,
) -> str | None:
    """``@router.post`` for the first decorator written as a.b(...).

    Only a chain of plain names qualifies, so the result never holds
    code such as a string argument or a call.
    """

    for decorator in node.decorator_list:
        if isinstance(decorator, ast.Call) and isinstance(
            decorator.func,
            ast.Attribute,
        ):
            name = _dotted_name(decorator.func)

            if name is not None:
                return f"@{name}"

    return None


def _parameters(
    node: ast.FunctionDef | ast.AsyncFunctionDef,
    in_class: bool,
) -> tuple[Parameter, ...]:
    arguments = node.args

    positional = [*arguments.posonlyargs, *arguments.args]

    defaults_start = len(positional) - len(arguments.defaults)

    result: list[Parameter] = [
        Parameter(
            name=argument.arg,
            kind="positional",
            required=index < defaults_start,
            is_positional_only=index < len(arguments.posonlyargs),
            stated_type=_stated_type(argument),
        )
        for index, argument in enumerate(positional)
    ]

    if arguments.vararg is not None:
        result.append(
            Parameter(
                name=arguments.vararg.arg,
                kind="args",
                required=False,
                stated_type=_stated_type(arguments.vararg),
            ),
        )

    result.extend(
        Parameter(
            name=argument.arg,
            kind="keyword",
            required=default is None,
            stated_type=_stated_type(argument),
        )
        for argument, default in zip(
            arguments.kwonlyargs,
            arguments.kw_defaults,
            strict=True,
        )
    )

    if arguments.kwarg is not None:
        result.append(
            Parameter(
                name=arguments.kwarg.arg,
                kind="kwargs",
                required=False,
                stated_type=_stated_type(arguments.kwarg),
            ),
        )

    is_static = any(
        _decorator_name(decorator) == "staticmethod"
        for decorator in node.decorator_list
    )

    if in_class and not is_static and positional:
        del result[0]

    return tuple(result)


def _stated_type(
    argument: ast.arg,
) -> str:
    return type_text(
        argument.annotation,
        lambda text: parse_python("", text),
    )


def _collect_imports(
    nodes: Sequence[ast.AST],
) -> tuple[ImportRef, ...]:
    """Every import in the file, and ``import_module("a.b")`` with a string."""

    found: list[ImportRef] = []
    may_fail = _imports_that_may_fail(nodes)

    for node in nodes:
        end_line = getattr(node, "end_lineno", None)

        if isinstance(node, ast.Import):
            found.extend(
                ImportRef(
                    module=alias.name,
                    level=0,
                    name=None,
                    alias=alias.asname,
                    line=alias.lineno,
                    end_line=end_line or alias.lineno,
                    may_fail=frozenset(may_fail.get(node, ())),
                )
                for alias in node.names
            )

        elif isinstance(node, ast.ImportFrom):
            found.extend(
                ImportRef(
                    module=node.module or "",
                    level=node.level,
                    name=alias.name,
                    alias=alias.asname,
                    line=alias.lineno,
                    end_line=end_line or alias.lineno,
                    may_fail=frozenset(may_fail.get(node, ())),
                )
                for alias in node.names
            )

        elif isinstance(node, ast.Call):
            module = _dynamic_module(node)

            if module is not None:
                found.append(
                    ImportRef(
                        module=module,
                        level=0,
                        name=None,
                        alias=None,
                        line=node.lineno,
                        end_line=end_line or node.lineno,
                        may_fail=frozenset(may_fail.get(node, ())),
                    ),
                )

    found.sort(
        key=lambda item: (item.line, item.end_line),
    )

    return tuple(found)


def _imports_that_may_fail(
    nodes: Sequence[ast.AST],
) -> dict[ast.AST, set[ImportFailure]]:
    """What is under ``except ImportError`` or ``suppress(ImportError)``.

    With the failures after which the code goes on. A handler that raises
    tells of the error, and a wider ``except Exception`` is there for
    other ones. What an inner block takes never gets to the outer one.
    """

    found: dict[ast.AST, set[ImportFailure]] = {}

    # Outer blocks come before those inside them.
    for block in nodes:
        if isinstance(block, (ast.Try, ast.TryStar)):
            taken = {
                failure: _goes_on_after(failure, block.handlers)
                for failure in _TAKES_IMPORT_ERRORS
            }

        elif isinstance(block, (ast.With, ast.AsyncWith)):
            taken = {
                failure: _is_suppressed(failure, block)
                for failure in _TAKES_IMPORT_ERRORS
            }

        else:
            continue

        if not any(goes_on is not None for goes_on in taken.values()):
            continue

        stack: list[ast.AST] = [*block.body]

        while stack:
            node = stack.pop()

            # A function's body runs later.
            if isinstance(node, (*_FUNCTIONS, ast.Lambda)):
                continue

            stack.extend(ast.iter_child_nodes(node))

            for failure, goes_on in taken.items():
                if goes_on:
                    found.setdefault(node, set()).add(failure)

                elif goes_on is not None and node in found:
                    found[node].discard(failure)

    return found


def _goes_on_after(
    failure: ImportFailure,
    handlers: Sequence[ast.ExceptHandler],
) -> bool | None:
    """What the first handler that takes it does; None if none does."""

    for handler in handlers:
        names = _caught_names(handler.type)

        if not names.isdisjoint(_TAKES_IMPORT_ERRORS[failure] | _TAKE_ALL):
            return not _raises(handler) and not names.isdisjoint(
                _TAKES_IMPORT_ERRORS[failure],
            )

    return None


def _is_suppressed(
    failure: ImportFailure,
    block: ast.With | ast.AsyncWith,
) -> bool | None:
    names = {
        name
        for item in block.items
        if isinstance(item.context_expr, ast.Call)
        and last_name(item.context_expr) == "suppress"
        for argument in item.context_expr.args
        for name in _caught_names(argument)
    }

    if not names.isdisjoint(_TAKES_IMPORT_ERRORS[failure]):
        return True

    return None if names.isdisjoint(_TAKE_ALL) else False


def _raises(
    handler: ast.ExceptHandler,
) -> bool:
    stack: list[ast.AST] = [*handler.body]

    while stack:
        node = stack.pop()

        if isinstance(node, ast.Raise):
            return True

        if not isinstance(node, (*_FUNCTIONS, ast.Lambda)):
            stack.extend(ast.iter_child_nodes(node))

    return False


def _caught_names(
    caught: ast.expr | None,
) -> set[str]:
    """The last names of the errors; a bare ``except`` takes all."""

    if caught is None:
        return {"BaseException"}

    types = caught.elts if isinstance(caught, ast.Tuple) else [caught]

    return {name for item in types if (name := last_name(item)) is not None}


def _dynamic_module(
    call: ast.Call,
) -> str | None:
    """The module of ``importlib.import_module("a.b")`` or ``__import__``."""

    function = call.func

    if isinstance(function, ast.Attribute):
        called = (
            function.attr == "import_module"
            and isinstance(function.value, ast.Name)
            and function.value.id == "importlib"
        )

    else:
        called = isinstance(function, ast.Name) and function.id in {
            "import_module",
            "__import__",
        }

    if not called or not call.args:
        return None

    first = call.args[0]

    if (
        isinstance(first, ast.Constant)
        and isinstance(first.value, str)
        and first.value
        and not first.value.startswith(".")
    ):
        return first.value

    return None


def _own_bindings(
    nodes: list[ast.stmt] | list[ast.expr],
) -> dict[str, bool]:
    """Names a scope binds; the value is True if any import binds it.

    Looks at the scope's own statements. Nested functions, classes and
    comprehensions are scopes of their own: only their names are bound.
    """

    names: dict[str, bool] = {}

    def bind(name: str, by_import: bool) -> None:
        names[name] = names.get(name, False) or by_import

    stack: list[ast.AST] = list(nodes)

    while stack:
        node = stack.pop()

        if isinstance(node, (*_FUNCTIONS, ast.ClassDef)):
            bind(node.name, False)

            continue

        if isinstance(node, _SCOPES):
            continue

        if isinstance(node, ast.Import):
            for alias in node.names:
                bind(
                    alias.asname or alias.name.split(".")[0],
                    True,
                )

        elif isinstance(node, ast.ImportFrom):
            for alias in node.names:
                if alias.name != "*":
                    bind(alias.asname or alias.name, True)

        elif isinstance(node, ast.Name) and isinstance(
            node.ctx,
            (ast.Store, ast.Del),
        ):
            bind(node.id, False)

        elif isinstance(node, ast.ExceptHandler) and node.name:
            bind(node.name, False)

        elif isinstance(node, (ast.MatchAs, ast.MatchStar)) and node.name:
            bind(node.name, False)

        elif isinstance(node, ast.MatchMapping) and node.rest:
            bind(node.rest, False)

        stack.extend(ast.iter_child_nodes(node))

    return names


class _ModuleUses(ast.NodeVisitor):
    """Dotted uses of imported names: ``indexing.indexer.X``.

    A name counts only where the import is what the name means: a
    parameter, a local variable or a class attribute of the same name
    hides it.
    """

    def __init__(self) -> None:
        self.found: list[tuple[str, int]] = []

        # (names bound, is a class body)
        self._scopes: list[tuple[dict[str, bool], bool]] = []

    def run(
        self,
        tree: ast.Module,
    ) -> None:
        self._scopes.append((_own_bindings(tree.body), False))

        for statement in tree.body:
            self.visit(statement)

    def _is_import(
        self,
        name: str,
    ) -> bool:
        for position in range(len(self._scopes) - 1, -1, -1):
            names, is_class = self._scopes[position]

            # A class body's names are not visible inside its methods.
            if is_class and position != len(self._scopes) - 1:
                continue

            if name in names:
                return names[name]

        return False

    def visit_Attribute(
        self,
        node: ast.Attribute,
    ) -> None:
        parts = [node.attr]

        base: ast.expr = node.value

        while isinstance(base, ast.Attribute):
            parts.append(base.attr)

            base = base.value

        if isinstance(base, ast.Name):
            if self._is_import(base.id):
                self.found.append(
                    (".".join([base.id, *reversed(parts)]), node.lineno),
                )

            return

        self.generic_visit(node)

    def _function(
        self,
        node: ast.FunctionDef | ast.AsyncFunctionDef | ast.Lambda,
    ) -> None:
        arguments = node.args

        type_params = [] if isinstance(node, ast.Lambda) else node.type_params

        for type_param in type_params:
            self.visit(type_param)

        for default in (*arguments.defaults, *arguments.kw_defaults):
            if default is not None:
                self.visit(default)

        if not isinstance(node, ast.Lambda):
            for decorator in node.decorator_list:
                self.visit(decorator)

            if node.returns is not None:
                self.visit(node.returns)

        for argument in (
            *arguments.posonlyargs,
            *arguments.args,
            *arguments.kwonlyargs,
            *(a for a in (arguments.vararg, arguments.kwarg) if a),
        ):
            if argument.annotation is not None:
                self.visit(argument.annotation)

        body = node.body if isinstance(node.body, list) else [node.body]

        names = _own_bindings(body)

        for argument in (
            *arguments.posonlyargs,
            *arguments.args,
            *arguments.kwonlyargs,
            *(a for a in (arguments.vararg, arguments.kwarg) if a),
        ):
            names[argument.arg] = False

        for type_param in type_params:
            names[_type_param_name(type_param)] = False

        self._scopes.append((names, False))

        for statement in body:
            self.visit(statement)

        self._scopes.pop()

    def visit_FunctionDef(
        self,
        node: ast.FunctionDef,
    ) -> None:
        self._function(node)

    def visit_AsyncFunctionDef(
        self,
        node: ast.AsyncFunctionDef,
    ) -> None:
        self._function(node)

    def visit_Lambda(
        self,
        node: ast.Lambda,
    ) -> None:
        self._function(node)

    def visit_ClassDef(
        self,
        node: ast.ClassDef,
    ) -> None:
        for type_param in node.type_params:
            self.visit(type_param)

        for outer in (*node.decorator_list, *node.bases, *node.keywords):
            self.visit(outer)

        names = _own_bindings(node.body)

        for type_param in node.type_params:
            names[_type_param_name(type_param)] = False

        self._scopes.append((names, True))

        for statement in node.body:
            self.visit(statement)

        self._scopes.pop()

    def _comprehension(
        self,
        node: ast.ListComp | ast.SetComp | ast.DictComp | ast.GeneratorExp,
    ) -> None:
        # The first iterable is evaluated in the enclosing scope.
        self.visit(node.generators[0].iter)

        names = _own_bindings(
            [generator.target for generator in node.generators],
        )

        self._scopes.append((names, False))

        for index, generator in enumerate(node.generators):
            if index:
                self.visit(generator.iter)

            self.visit(generator.target)

            for condition in generator.ifs:
                self.visit(condition)

        if isinstance(node, ast.DictComp):
            self.visit(node.key)
            self.visit(node.value)

        else:
            self.visit(node.elt)

        self._scopes.pop()

    def visit_ListComp(
        self,
        node: ast.ListComp,
    ) -> None:
        self._comprehension(node)

    def visit_SetComp(
        self,
        node: ast.SetComp,
    ) -> None:
        self._comprehension(node)

    def visit_DictComp(
        self,
        node: ast.DictComp,
    ) -> None:
        self._comprehension(node)

    def visit_GeneratorExp(
        self,
        node: ast.GeneratorExp,
    ) -> None:
        self._comprehension(node)
