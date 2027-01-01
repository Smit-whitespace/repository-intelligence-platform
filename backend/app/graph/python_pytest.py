"""How pytest and unittest.mock are written: fixtures, marks, patches.

Only the tree is looked at; pytest itself is never loaded. Standard
library only.
"""

import ast
from collections.abc import Iterable, Sequence
from typing import Literal

from app.graph.python_nodes import FunctionNode, last_name, string_in


def required_arguments(
    arguments: ast.arguments,
) -> list[ast.arg]:
    """Those without a default, which pytest leaves alone."""

    positional = [*arguments.posonlyargs, *arguments.args]

    return [
        *positional[: len(positional) - len(arguments.defaults)],
        *(
            argument
            for argument, default in zip(
                arguments.kwonlyargs,
                arguments.kw_defaults,
                strict=True,
            )
            if default is None
        ),
    ]


def fixture_name_of(
    node: FunctionNode,
) -> str | None:
    """The name a pytest fixture goes by, or None if it is not one."""

    for decorator in node.decorator_list:
        if last_name(decorator) != "fixture":
            continue

        given = [
            string_in(keyword.value)
            for keyword in (
                decorator.keywords if isinstance(decorator, ast.Call) else []
            )
            if keyword.arg == "name"
        ]

        return given[0] if given else node.name

    return None


def strings_of_marks(
    decorators: Iterable[ast.expr],
    name: Literal["usefixtures", "parametrize"],
) -> list[tuple[str, int]]:
    """Fixed strings, and their lines, given to a pytest mark.

    For ``parametrize`` only the names count, not the values, and
    ``indirect`` leaves them to the fixtures of those names.
    """

    found: list[tuple[str, int]] = []

    for decorator in decorators:
        if (
            not isinstance(decorator, ast.Call)
            or last_name(decorator) != name
            or any(item.arg == "indirect" for item in decorator.keywords)
        ):
            continue

        arguments = decorator.args

        if name == "parametrize":
            arguments = arguments[:1] or [
                item.value
                for item in decorator.keywords
                if item.arg == "argnames"
            ]

        for argument in arguments:
            items = (
                argument.elts
                if isinstance(argument, (ast.Tuple, ast.List))
                else [argument]
            )

            for item in items:
                text = string_in(item)

                if text is not None:
                    found.append((text, item.lineno))

    return found


def body_marks(
    body: Sequence[ast.stmt],
) -> list[ast.expr]:
    """The marks in ``pytestmark = [...]`` of a file or class."""

    marks: list[ast.expr] = []

    for node in body:
        if isinstance(node, ast.Assign) and any(
            isinstance(item, ast.Name) and item.id == "pytestmark"
            for item in node.targets
        ):
            marks.extend(
                node.value.elts
                if isinstance(node.value, (ast.List, ast.Tuple))
                else [node.value],
            )

    return marks


def is_patch(
    function: ast.expr,
) -> bool:
    """``patch`` of unittest.mock or pytest-mock, not of a web client."""

    if isinstance(function, ast.Attribute):
        owner = last_name(function.value)

        return function.attr == "patch" and (
            owner == "mock" or owner.endswith("mocker")
        )

    return isinstance(function, ast.Name) and function.id == "patch"
