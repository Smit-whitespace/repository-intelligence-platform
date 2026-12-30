"""Small questions about the tree of one Python file.

What a statement binds, how a function is written, which names a file
exports. Standard library only.
"""

import ast
from collections.abc import Collection, Iterator, Sequence
from typing import Literal

FunctionNode = ast.FunctionDef | ast.AsyncFunctionDef

_INIT_MAKERS = frozenset(
    {"attrs", "dataclass", "define", "frozen", "mutable"},
)


# Class decorators that add nothing a caller could use unseen.
_PLAIN_CLASS_DECORATORS = frozenset(
    {"dataclass_transform", "final", "runtime_checkable", "total_ordering"},
)

_PLAIN_METACLASSES = frozenset({"ABCMeta", "type"})

# Methods that change a list.
_LIST_CHANGES = frozenset(
    {"append", "clear", "extend", "insert", "pop", "remove"},
)


def bound_names(
    body: Sequence[ast.AST],
) -> Iterator[tuple[str, Literal["global", "nonlocal"] | None]]:
    """Names a scope binds; the ``global`` and ``nonlocal`` ones last."""

    declared: list[tuple[str, Literal["global", "nonlocal"]]] = []
    stack: list[ast.AST] = list(body)

    while stack:
        node = stack.pop()

        if isinstance(
            node,
            (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef),
        ):
            yield node.name, None

        elif isinstance(
            node,
            (ast.ListComp, ast.SetComp, ast.GeneratorExp, ast.DictComp),
        ):
            # Its own names stay inside, except those given with ``:=``.
            for inner in ast.walk(node):
                if isinstance(inner, ast.NamedExpr):
                    yield inner.target.id, None

        elif isinstance(node, (ast.Import, ast.ImportFrom)):
            for alias in node.names:
                yield import_name(node, alias), None

        elif isinstance(node, ast.Global):
            declared.extend((name, "global") for name in node.names)

        elif isinstance(node, ast.Nonlocal):
            declared.extend((name, "nonlocal") for name in node.names)

        elif not isinstance(node, ast.Lambda):
            name = _name_given_by(node)

            if name:
                yield name, None

            stack.extend(ast.iter_child_nodes(node))

    yield from declared


def only_functions(
    body: Sequence[ast.stmt],
) -> frozenset[str]:
    """The names of a class body that nothing but a ``def`` binds."""

    functions = set()
    others = []

    for node in body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            functions.add(node.name)

        else:
            others.append(node)

    return frozenset(
        functions.difference(name for name, _ in bound_names(others)),
    )


def _name_given_by(
    node: ast.AST,
) -> str | None:
    """The name that this node itself binds, if any."""

    if isinstance(node, ast.Name):
        return None if isinstance(node.ctx, ast.Load) else node.id

    if isinstance(node, (ast.ExceptHandler, ast.MatchAs, ast.MatchStar)):
        return node.name

    return node.rest if isinstance(node, ast.MatchMapping) else None


def import_name(
    node: ast.Import | ast.ImportFrom,
    alias: ast.alias,
) -> str:
    """``import a.b`` binds ``a``."""

    if alias.asname or isinstance(node, ast.ImportFrom):
        return alias.asname or alias.name

    return alias.name.partition(".")[0]


def returns_receiver(
    node: FunctionNode,
) -> bool:
    """``def f(self: T) -> T``, the older way to write ``Self``."""

    first = [*node.args.posonlyargs, *node.args.args][:1]

    return (
        bool(first)
        and isinstance(first[0].annotation, ast.Name)
        and isinstance(node.returns, ast.Name)
        and first[0].annotation.id == node.returns.id
    )


def first_argument(
    node: FunctionNode,
    *,
    is_method: bool,
) -> ast.expr | None:
    """The stated type of the first argument a call gives."""

    arguments = [*node.args.posonlyargs, *node.args.args]
    first = arguments[1:2] if is_method else arguments[:1]

    return first[0].annotation if first else None


def all_arguments(
    arguments: ast.arguments,
) -> list[ast.arg]:
    return [
        *arguments.posonlyargs,
        *arguments.args,
        *arguments.kwonlyargs,
        *(item for item in (arguments.vararg, arguments.kwarg) if item),
    ]


def makes_init(
    decorator: ast.expr,
) -> bool:
    """``@dataclass``, or the same of attrs, unless ``init=False``."""

    return last_name(decorator) in _INIT_MAKERS and not (
        isinstance(decorator, ast.Call)
        and any(
            item.arg == "init"
            and isinstance(item.value, ast.Constant)
            and item.value.value is False
            for item in decorator.keywords
        )
    )


def is_remade(
    node: ast.ClassDef,
) -> bool:
    """Whether a decorator or metaclass may give a class more than it has."""

    return any(
        last_name(item) not in _INIT_MAKERS | _PLAIN_CLASS_DECORATORS
        for item in node.decorator_list
    ) or any(
        item.arg == "metaclass"
        and last_name(item.value) not in _PLAIN_METACLASSES
        for item in node.keywords
    )


def exported_names(
    tree: ast.Module,
) -> frozenset[str] | None:
    """The names in ``__all__``; None if there is none or it is built."""

    names: set[str] | None = None
    written: set[ast.expr] = set()

    for node in tree.body:
        targets = (
            node.targets
            if isinstance(node, ast.Assign)
            else [node.target]
            if isinstance(node, (ast.AnnAssign, ast.AugAssign))
            else []
        )

        if not any(
            isinstance(item, ast.Name) and item.id == "__all__"
            for item in targets
        ):
            continue

        value = getattr(node, "value", None)

        if not isinstance(value, (ast.List, ast.Tuple)):
            return None

        if isinstance(node, ast.AugAssign) and names is None:
            # It starts in another file.
            return None

        texts = [string_in(item) for item in value.elts]

        if None in texts:
            return None

        kept = names if isinstance(node, ast.AugAssign) and names else set()
        names = kept | {text for text in texts if text is not None}
        written.update(targets)

    if names is None or _is_changed(tree, "__all__", written):
        return None

    return frozenset(names)


def _is_changed(
    tree: ast.Module,
    name: str,
    known: Collection[ast.expr],
) -> bool:
    """Whether a list is changed anywhere but at these places."""

    for node in ast.walk(tree):
        if isinstance(node, ast.Name):
            changed: ast.expr = node

            if isinstance(node.ctx, ast.Load) or node in known:
                continue

        elif isinstance(node, ast.Attribute):
            if node.attr not in _LIST_CHANGES:
                continue

            changed = node.value

        elif isinstance(node, ast.Subscript):
            if isinstance(node.ctx, ast.Load):
                continue

            changed = node.value

        else:
            continue

        if isinstance(changed, ast.Name) and changed.id == name:
            return True

    return False


def operands_of(
    node: ast.BinOp,
) -> list[ast.expr]:
    """``a``, ``b`` and ``c`` of ``a + b + c``."""

    operands = [node.right]

    while isinstance(node.left, ast.BinOp):
        node = node.left
        operands.append(node.right)

    operands.append(node.left)
    operands.reverse()

    return operands


def last_name(
    node: ast.expr,
) -> str:
    """``c`` for ``a.b.c``, called or not; "" for anything else."""

    if isinstance(node, ast.Call):
        node = node.func

    if isinstance(node, ast.Attribute):
        return node.attr

    return node.id if isinstance(node, ast.Name) else ""


def string_in(
    node: ast.expr,
) -> str | None:
    """The text of a fixed string."""

    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value

    return None
