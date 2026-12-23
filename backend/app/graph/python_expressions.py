"""Read the expressions of a Python file: what each one stands for.

Standard library only.
"""

import ast

from app.graph.python_annotations import AnnotationReader
from app.graph.python_nodes import last_name, operands_of, string_in
from app.graph.python_pytest import is_patch
from app.graph.python_scopes import Scope
from app.graph.python_terms import (
    Call,
    Display,
    Dotted,
    Either,
    Member,
    Stated,
    Super,
    Term,
    part_of,
)
from app.graph.uses import CallShape

_ComprehensionNode = (
    ast.ListComp | ast.SetComp | ast.GeneratorExp | ast.DictComp
)


class ExpressionReader(AnnotationReader):
    """Reads everything that has a value."""

    def __init__(
        self,
        path: str,
    ) -> None:
        super().__init__(path)
        self._readers.update(
            {
                ast.Call: self._call,
                ast.Subscript: self._subscript,
                ast.Await: self._await,
                ast.NamedExpr: self._named,
                ast.BoolOp: self._bool,
                ast.BinOp: self._binary,
                ast.IfExp: self._conditional,
                ast.List: self._display,
                ast.Set: self._display,
                ast.Tuple: self._display,
                ast.Dict: self._dict,
                ast.Lambda: self._lambda,
                ast.ListComp: self._comprehension,
                ast.SetComp: self._comprehension,
                ast.GeneratorExp: self._comprehension,
                ast.DictComp: self._comprehension,
            },
        )

    def _call(
        self,
        node: ast.Call,
    ) -> Term | None:
        name = last_name(node.func)

        if name == "super" and isinstance(node.func, ast.Name):
            self._visit_all(node.args)

            return self._super(node)

        if name == "cast" and len(node.args) == 2:
            self._visit(node.func)
            self._visit(node.args[1])

            return Stated(self._annotation(node.args[0]))

        function = self._named_thing(node.func, "call", node.end_lineno)

        if function is not None and isinstance(node.func, ast.Call):
            # ``type(self)(...)`` makes an object without naming its class.
            self._use(
                function,
                node.func.end_lineno or node.lineno,
                "call",
                node.end_lineno,
            )

        if function is not None and isinstance(
            node.func,
            (ast.Name, ast.Attribute, ast.Call),
        ):
            # The last thing noted is this call.
            self.sites[-1].call = _call_shape(node)

        arguments = tuple(self._visit(argument) for argument in node.args)
        self._visit_all(keyword.value for keyword in node.keywords)
        self._patched(node, arguments)

        return None if function is None else Call(function, arguments)

    def _super(
        self,
        node: ast.Call,
    ) -> Term | None:
        if not self._place.owners:
            return None

        owner = self._place.owners[0]

        # ``super(X, self)`` means the same if X is the class around it.
        if node.args and last_name(
            node.args[0],
        ) != owner.qualified_name.rpartition(".")[2]:
            return None

        return Super(owner)

    def _patched(
        self,
        node: ast.Call,
        arguments: tuple[Term | None, ...],
    ) -> None:
        """What ``monkeypatch.setattr`` or ``patch`` replaces in a test."""

        function = node.func
        name = last_name(function)
        on_object = isinstance(function, ast.Attribute) and (
            name in {"setattr", "delattr"}
            or (name == "object" and is_patch(function.value))
        )

        if not node.args or not (on_object or is_patch(function)):
            return

        dotted = string_in(node.args[0])

        if dotted is not None:
            if "." in dotted and name != "object":
                line = node.args[0].lineno
                self._use(Dotted(self.path, dotted), line, "test")

            return

        attribute = string_in(node.args[1]) if len(node.args) > 1 else None

        if on_object and attribute is not None and arguments[0] is not None:
            self._use(
                Member(arguments[0], attribute),
                node.args[1].lineno,
                "test",
            )

    def _subscript(
        self,
        node: ast.Subscript,
    ) -> Term | None:
        term = self._visit(node.value)
        self._visit(node.slice)

        if isinstance(node.slice, ast.Slice):
            return part_of(term, "slice")

        index = (
            node.slice.value
            if isinstance(node.slice, ast.Constant)
            and isinstance(node.slice.value, int)
            else None
        )

        return part_of(term, "item", index)

    def _await(
        self,
        node: ast.Await,
    ) -> Term | None:
        # The type stated for an async function is what awaiting it gives.
        return self._visit(node.value)

    def _named(
        self,
        node: ast.NamedExpr,
    ) -> Term | None:
        term = self._visit(node.value)
        self._bind(node.target, term)

        return term

    def _bool(
        self,
        node: ast.BoolOp,
    ) -> Term | None:
        return Either(tuple(self._visit(value) for value in node.values))

    def _binary(
        self,
        node: ast.BinOp,
    ) -> None:
        # A loop, so that a long sum is not deep.
        for operand in operands_of(node):
            self._visit(operand)

    def _conditional(
        self,
        node: ast.IfExp,
    ) -> Term | None:
        self._visit(node.test)

        return Either((self._visit(node.body), self._visit(node.orelse)))

    def _display(
        self,
        node: ast.List | ast.Set | ast.Tuple,
    ) -> Term | None:
        has_star = any(isinstance(item, ast.Starred) for item in node.elts)

        return Display(
            # After ``*xs`` no place in a tuple is sure.
            "tuple"
            if isinstance(node, ast.Tuple) and not has_star
            else "list",
            tuple(
                part_of(self._visit(element.value), "element")
                if isinstance(element, ast.Starred)
                else self._visit(element)
                for element in node.elts
            ),
        )

    def _dict(
        self,
        node: ast.Dict,
    ) -> Term | None:
        self._visit_all(node.keys)

        return Display(
            "dict",
            tuple(
                self._visit(value)
                if key is not None
                else part_of(self._visit(value), "values")
                for key, value in zip(node.keys, node.values, strict=True)
            ),
        )

    def _lambda(
        self,
        node: ast.Lambda,
    ) -> None:
        self._visit_all((*node.args.defaults, *node.args.kw_defaults))
        self._scopes.append(Scope(self._parameters(node.args)))
        self._visit(node.body)
        self._scopes.pop()

    def _comprehension(
        self,
        node: _ComprehensionNode,
    ) -> Term | None:
        # The first iterable is evaluated in the enclosing scope.
        first = self._visit(node.generators[0].iter)
        scope = Scope()
        self._open(scope, [item.target for item in node.generators])
        self._scopes.append(scope)

        for index, generator in enumerate(node.generators):
            source = self._visit(generator.iter) if index else first
            self._bind(generator.target, part_of(source, "element"))
            self._visit_all(generator.ifs)

        if isinstance(node, ast.DictComp):
            self._visit(node.key)
            result = Display("dict", (self._visit(node.value),))

        else:
            result = Display("list", (self._visit(node.elt),))

        self._scopes.pop()

        return result


def _call_shape(
    node: ast.Call,
) -> CallShape:
    stars = sum(isinstance(item, ast.Starred) for item in node.args)

    return CallShape(
        positional=len(node.args) - stars,
        keywords=frozenset(
            item.arg for item in node.keywords if item.arg is not None
        ),
        has_star=stars > 0,
        has_double_star=any(item.arg is None for item in node.keywords),
    )
