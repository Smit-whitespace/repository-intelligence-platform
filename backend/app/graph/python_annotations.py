"""Read names, and the types that are written in a Python file.

Standard library only.
"""

import ast
from collections.abc import Callable, Iterable, Sequence

from app.graph.python_nodes import all_arguments, last_name, operands_of
from app.graph.python_reader import parse_python
from app.graph.python_scopes import Scope, Scopes
from app.graph.python_terms import (
    Applied,
    Display,
    Either,
    Member,
    Nothing,
    Receiver,
    Stated,
    Term,
    Variable,
    is_private,
    part_of,
)
from app.graph.syntax import Unreadable
from app.graph.uses import UseKind


class NameReader(Scopes):
    """Reads names, and what is assigned to them."""

    def __init__(
        self,
        path: str,
    ) -> None:
        super().__init__(path)
        # What reads each kind of node; the classes below add theirs.
        self._readers: dict[
            type[ast.AST],
            Callable[..., Term | None],
        ] = {
            ast.Name: self._name,
            ast.Attribute: self._attribute,
        }

    def _visit(
        self,
        node: ast.AST,
    ) -> Term | None:
        """Read any node; what it stands for if it is an expression."""

        reader = self._readers.get(type(node))

        if reader is not None:
            return reader(node)

        for child in ast.iter_child_nodes(node):
            self._visit(child)

        return None

    def _visit_all(
        self,
        nodes: Iterable[ast.AST | None],
    ) -> None:
        for node in nodes:
            if node is not None:
                self._visit(node)

    def _named_thing(
        self,
        node: ast.expr,
        kind: UseKind,
        end_line: int | None = None,
    ) -> Term | None:
        """Read an expression whose last name is used in this way."""

        if isinstance(node, ast.Name):
            return self._name(node, kind, end_line)

        if isinstance(node, ast.Attribute):
            return self._attribute(node, kind, end_line)

        return self._visit(node)

    def _name(
        self,
        node: ast.Name,
        kind: UseKind = "name",
        end_line: int | None = None,
    ) -> Term | None:
        if not isinstance(node.ctx, ast.Load):
            self._put(node.id, None)

            return None

        term = self._look_up(node.id, as_type=kind in {"type", "base"})
        self._use(term, node.lineno, kind, end_line)

        return term

    def _attribute(
        self,
        node: ast.Attribute,
        kind: UseKind = "name",
        end_line: int | None = None,
    ) -> Term | None:
        # In a type, ``a`` of ``a.b`` is part of the type too.
        owner = self._named_thing(
            node.value,
            "type" if kind == "type" else "name",
        )

        if owner is None:
            return None

        term = Member(
            owner,
            node.attr,
            self._place.owners[0]
            if self._place.owners and is_private(node.attr)
            else None,
        )
        # The name is the last thing in ``a.b.c``, maybe lines below a.
        self._use(term, node.end_lineno or node.lineno, kind, end_line)

        return term

    def _bind(
        self,
        target: ast.AST,
        term: Term | None,
    ) -> None:
        """Note what an assignment gives to its target."""

        if isinstance(target, ast.Name):
            self._put(target.id, term)

        elif isinstance(target, (ast.Tuple, ast.List)):
            after_star = False

            for index, element in enumerate(target.elts):
                after_star = after_star or isinstance(element, ast.Starred)
                self._bind(
                    element,
                    None if after_star else part_of(term, "item", index),
                )

        elif isinstance(target, ast.Starred):
            self._bind(target.value, None)

        elif isinstance(target, ast.Attribute):
            self._attribute(target)
            self._put_on_self(target, term)

        else:
            self._visit(target)

    def _put_on_self(
        self,
        target: ast.Attribute,
        term: Term | None,
    ) -> None:
        if not isinstance(target.value, ast.Name):
            return

        holder = self._look_up(target.value.id)

        if not isinstance(holder, Variable) or len(holder.values) != 1:
            return

        receiver = holder.values[0]

        if isinstance(receiver, Receiver):
            receiver.owner.members.setdefault(
                target.attr,
                Variable(target.attr),
            ).values.append(term)


class AnnotationReader(NameReader):
    """Reads types, and the parameters that have them."""

    def __init__(
        self,
        path: str,
    ) -> None:
        super().__init__(path)
        self._readers.update(
            {
                ast.Constant: self._constant,
            },
        )

    def _annotation(
        self,
        node: ast.expr,
    ) -> Term | None:
        """Read a type; the names in it are uses of the kind "type"."""

        if isinstance(node, ast.Constant):
            if isinstance(node.value, str):
                return self._quoted(node.value, node.lineno)

            return self._constant(node)

        if isinstance(node, (ast.Name, ast.Attribute)):
            return self._named_thing(node, "type")

        if isinstance(node, ast.BinOp):
            return Either(
                tuple(self._annotation(item) for item in operands_of(node)),
            )

        if isinstance(node, (ast.List, ast.Tuple)):
            return Display(
                "tuple",
                tuple(self._annotation(item) for item in node.elts),
            )

        if isinstance(node, ast.Subscript):
            return self._applied(node)

        self._visit(node)

        return None

    def _applied(
        self,
        node: ast.Subscript,
    ) -> Term | None:
        base = self._annotation(node.value)
        name = last_name(node.value)

        if base is None or name == "Literal":
            return None

        arguments = (
            node.slice.elts
            if isinstance(node.slice, ast.Tuple)
            else [node.slice]
        )

        # Only the first in Annotated is a type; the others are values.
        types = arguments[:1] if name == "Annotated" else arguments
        applied = Applied(
            base,
            tuple(self._annotation(item) for item in types),
            passes_on=(
                self._type_passed_on(arguments[0].elts[0], arguments[1])
                if name == "Callable"
                and len(arguments) == 2
                and isinstance(arguments[0], ast.List)
                and len(arguments[0].elts) == 1
                else None
            ),
        )
        self._visit_all(arguments[len(types) :])

        return applied

    def _type_passed_on(
        self,
        given: ast.expr | None,
        returned: ast.expr | None,
    ) -> Term | None:
        """``T`` if both are ``T``, or both ``Callable[P, T]``."""

        if (
            given is None
            or returned is None
            or ast.dump(given) != ast.dump(returned)
        ):
            return None

        while isinstance(returned, ast.Subscript):
            inner = returned.slice
            returned = inner.elts[-1] if isinstance(inner, ast.Tuple) else inner

        if not isinstance(returned, ast.Name):
            return None

        return self._look_up(returned.id)

    def _quoted(
        self,
        text: str,
        line: int,
    ) -> Term | None:
        """Read a type in quotes, as for a class further down."""

        try:
            body = parse_python(self.path, text.strip()).body

        except Unreadable:
            return None

        if len(body) != 1 or not isinstance(body[0], ast.Expr):
            return None

        before = len(self.sites)
        term = self._annotation(body[0].value)

        for site in self.sites[before:]:
            site.line = site.end_line = line

        return term

    def _constant(
        self,
        node: ast.Constant,
    ) -> Term | None:
        return Nothing() if node.value is None else None

    def _parameters(
        self,
        arguments: ast.arguments,
    ) -> dict[str, Variable]:
        found: dict[str, Variable] = {}

        for argument in all_arguments(arguments):
            term: Term | None = None

            if argument.annotation is not None:
                term = Stated(self._annotation(argument.annotation))

                if argument is arguments.vararg:
                    term = Display("list", (term,))

                elif argument is arguments.kwarg:
                    term = Display("dict", (term,))

            found[argument.arg] = Variable(argument.arg, values=[term])

        return found

    def _add_type_parameters(
        self,
        parameters: Sequence[ast.type_param],
    ) -> None:
        """Open a scope for ``T`` of ``def f[T]``, if there is any."""

        if not parameters:
            return

        names = [str(getattr(item, "name", "")) for item in parameters]
        self._scopes.append(
            Scope(
                # What ``T`` stands for is unknown.
                {name: Variable(name, values=[None]) for name in names},
                is_types=True,
            ),
        )

        for parameter in parameters:
            if isinstance(parameter, ast.TypeVar) and parameter.bound:
                self._annotation(parameter.bound)
