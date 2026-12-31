"""Read what the names in one Python file stand for.

One walk over a file's tree notes every place where a name is used and
what this file alone says about it: which variable, parameter or import
it is, under Python's scope rules. Nothing here looks at another file, so
the result can be kept until the text changes; ``python_uses`` joins the
files of a project.

The class that walks is cut into layers, one for each kind of code:
scopes, names, types, expressions, statements, definitions. Standard
library only.
"""

import ast
from collections.abc import Sequence
from dataclasses import replace

from app.graph.python_exports import exported_names
from app.graph.python_expressions import ExpressionReader
from app.graph.python_nodes import (
    FunctionNode,
    first_argument,
    import_name,
    is_remade,
    last_name,
    makes_init,
    only_functions,
    returns_receiver,
)
from app.graph.python_pytest import (
    body_marks,
    fixture_name_of,
    required_arguments,
    strings_of_marks,
)
from app.graph.python_reader import parse_python, read_python_tree
from app.graph.python_scopes import Place, Scope
from app.graph.python_terms import (
    ClassFacts,
    Fixture,
    FunctionFacts,
    Imported,
    Member,
    PythonFile,
    Receiver,
    Stated,
    Term,
    Unbound,
    Variable,
    part_of,
)
from app.graph.syntax import ImportRef

_CLASS_METHODS = frozenset(
    {"__new__", "__init_subclass__", "__class_getitem__"},
)

# ``@size.setter`` above the second ``def size``.
_ACCESSORS = frozenset({"setter", "deleter", "getter"})

_PROPERTIES = frozenset({"abstractproperty", "cached_property", "property"})


def read_python_file(
    path: str,
    text: str,
) -> PythonFile:
    """Read one file; raise ``Unreadable`` if it cannot be read."""

    tree = parse_python(
        path,
        text,
    )
    walk = Walk(
        path,
    )
    walk.run(
        tree,
    )
    syntax = read_python_tree(
        path,
        tree,
    )

    if walk.stopped:
        syntax = replace(
            syntax,
            partly_read=True,
        )

    return PythonFile(
        syntax=syntax,
        names=walk.module.names,
        star_imports=tuple(walk.star_imports),
        exported=exported_names(tree) if "__all__" in text else None,
        classes=tuple(walk.classes),
        sites=tuple(
            site
            for site in walk.sites
            if _may_lead_somewhere(site.term, bool(walk.star_imports))
        ),
    )


def _may_lead_somewhere(
    term: Term,
    has_star_imports: bool,
) -> bool:
    """False for builtins and for names nothing is known about."""

    while isinstance(term, Member):
        term = term.owner

    if isinstance(term, Unbound):
        return has_star_imports

    if isinstance(term, Variable) and term.key is None:
        return any(value is not None for value in term.values)

    return True


class StatementReader(ExpressionReader):
    """Reads statements, except functions and classes."""

    def __init__(
        self,
        path: str,
    ) -> None:
        super().__init__(path)
        self.star_imports: list[ImportRef] = []
        self._readers.update(
            {
                ast.Import: self._import,
                ast.ImportFrom: self._import,
                ast.Assign: self._assign,
                ast.AnnAssign: self._annotated_assign,
                ast.AugAssign: self._augmented_assign,
                ast.TypeAlias: self._type_alias,
                ast.For: self._for,
                ast.AsyncFor: self._for,
                ast.With: self._with,
                ast.AsyncWith: self._with,
                ast.If: self._if,
                ast.ExceptHandler: self._except,
                ast.Delete: self._delete,
                ast.MatchAs: self._capture,
                ast.MatchStar: self._capture,
                ast.MatchMapping: self._capture,
            },
        )

    def _import(
        self,
        node: ast.Import | ast.ImportFrom,
    ) -> None:
        is_from = isinstance(node, ast.ImportFrom)

        for alias in node.names:
            ref = ImportRef(
                module=(
                    node.module or ""
                    if isinstance(node, ast.ImportFrom)
                    else alias.name
                ),
                level=node.level if isinstance(node, ast.ImportFrom) else 0,
                name=alias.name if is_from else None,
                alias=alias.asname,
                line=alias.lineno,
                end_line=node.end_lineno or alias.lineno,
            )

            if alias.name == "*":
                # Allowed at module level only.
                self.star_imports.append(ref)

                continue

            term = Imported(self.path, ref)
            self._put(import_name(node, alias), term)

            if is_from:
                self._use(term, alias.lineno, "import")

    def _assign(
        self,
        node: ast.Assign,
    ) -> None:
        term = self._visit(node.value)

        for target in node.targets:
            self._bind(target, term)

    def _annotated_assign(
        self,
        node: ast.AnnAssign,
    ) -> None:
        annotation = self._annotation(node.annotation)

        if node.value is not None:
            self._visit(node.value)

        self._bind(node.target, Stated(annotation))

    def _augmented_assign(
        self,
        node: ast.AugAssign,
    ) -> None:
        # ``x += y`` nearly always leaves the type of x as it was.
        self._visit(node.value)

        if not isinstance(node.target, ast.Name):
            self._visit(node.target)

    def _type_alias(
        self,
        node: ast.TypeAlias,
    ) -> None:
        depth = len(self._scopes)
        self._add_type_parameters(node.type_params)
        self._annotation(node.value)
        del self._scopes[depth:]
        self._bind(node.name, None)

    def _for(
        self,
        node: ast.For | ast.AsyncFor,
    ) -> None:
        self._bind(node.target, part_of(self._visit(node.iter), "element"))
        self._visit_all(node.body)
        self._visit_all(node.orelse)

    def _with(
        self,
        node: ast.With | ast.AsyncWith,
    ) -> None:
        for item in node.items:
            term = self._visit(item.context_expr)

            if item.optional_vars is not None:
                self._bind(item.optional_vars, part_of(term, "entered"))

        self._visit_all(node.body)

    def _if(
        self,
        node: ast.If,
    ) -> None:
        # A loop, so that a long run of ``elif`` is not deep.
        while True:
            self._visit(node.test)
            self._visit_all(node.body)

            if len(node.orelse) != 1 or not isinstance(
                node.orelse[0],
                ast.If,
            ):
                break

            node = node.orelse[0]

        self._visit_all(node.orelse)

    def _except(
        self,
        node: ast.ExceptHandler,
    ) -> None:
        term = None if node.type is None else self._visit(node.type)

        if node.name is None:
            self._visit_all(node.body)

            return

        # Python deletes the name after the handler, so each handler has
        # a variable of its own.
        names = self._scopes[-1].names
        before = names[node.name]
        names[node.name] = Variable(
            node.name,
            values=[part_of(term, "raised")],
        )
        self._visit_all(node.body)
        names[node.name] = before

    def _delete(
        self,
        node: ast.Delete,
    ) -> None:
        for target in node.targets:
            if not isinstance(target, ast.Name):
                self._visit(target)

    def _capture(
        self,
        node: ast.MatchAs | ast.MatchStar | ast.MatchMapping,
    ) -> None:
        name = node.rest if isinstance(node, ast.MatchMapping) else node.name

        if name is not None:
            self._put(name, None)

        self._visit_all(ast.iter_child_nodes(node))


class Walk(StatementReader):
    """One walk over a file. ``stopped`` if a part was too deep for it."""

    def __init__(
        self,
        path: str,
    ) -> None:
        super().__init__(path)
        self.classes: list[ClassFacts] = []
        self.stopped = False
        self._readers.update(
            {
                ast.FunctionDef: self._function,
                ast.AsyncFunctionDef: self._function,
                ast.ClassDef: self._class,
            },
        )

    def run(
        self,
        tree: ast.Module,
    ) -> None:
        self._open(
            self.module,
            tree.body,
        )

        for name, variable in self.module.names.items():
            variable.key = (self.path, name)

        self._place = Place(given=self._marks(body_marks(tree.body), ()))
        place = self._place

        for statement in tree.body:
            try:
                self._visit(
                    statement,
                )

            except RecursionError:
                # Only this statement is too deep. Keep what it gave.
                self.stopped = True
                self._scopes = [self.module]
                self._place = place

    def _function(
        self,
        node: FunctionNode,
    ) -> None:
        owner = self._place.owners[0] if self._scopes[-1].is_class else None
        decorators = [last_name(item) for item in node.decorator_list]
        facts = FunctionFacts(
            self.path,
            f"{self._place.prefix}{node.name}",
            node.lineno,
            is_property=not _PROPERTIES.isdisjoint(decorators),
            is_cached="cached_property" in decorators,
            is_context_manager=not {
                "contextmanager",
                "asynccontextmanager",
            }.isdisjoint(decorators),
            is_overload="overload" in decorators,
            fixture_name=fixture_name_of(node),
        )
        self._put_function(node.name, facts, decorators)

        before = self._enter(node.name)
        facts.decorators = tuple(
            self._visit(item)
            for item, name in zip(node.decorator_list, decorators, strict=True)
            # Its own name there says nothing about who uses it.
            if name not in _ACCESSORS
        )
        self._visit_all((*node.args.defaults, *node.args.kw_defaults))
        depth = len(self._scopes)
        self._add_type_parameters(node.type_params)

        parameters = self._parameters(node.args)
        _set_receiver(node, parameters, owner, decorators)

        if node.returns is not None:
            returned = self._annotation(node.returns)
            facts.returns.append(
                Unbound(self.path, "Self")
                if owner is not None and returns_receiver(node)
                else returned,
            )

        facts.passes_on = self._type_passed_on(
            first_argument(node, is_method=owner is not None),
            node.returns,
        )

        if not before.in_function:
            self._fixtures(node, facts)

        scope = Scope()
        self._open(scope, node.body)
        scope.names.update(parameters)
        self._scopes.append(scope)
        self._visit_all(node.body)
        del self._scopes[depth:]
        self._place = before

    def _put_function(
        self,
        name: str,
        facts: FunctionFacts,
        decorators: Sequence[str],
    ) -> None:
        """Bind a function; overloads and setters join the one before."""

        variable = self._look_up(name)
        earlier = (
            variable.values[-1]
            if isinstance(variable, Variable) and variable.values
            else None
        )

        if isinstance(earlier, FunctionFacts):
            if not _ACCESSORS.isdisjoint(decorators):
                return

            if earlier.is_overload:
                if facts.is_overload:
                    # Filled in when its annotations are read.
                    facts.returns = earlier.returns

                return

        self._put(name, facts)

    def _fixtures(
        self,
        node: FunctionNode,
        facts: FunctionFacts,
    ) -> None:
        """What pytest passes to a test or to another fixture."""

        owners = self._place.owners
        given = self._place.given | self._marks(node.decorator_list, owners)

        if facts.fixture_name is None and not node.name.startswith("test"):
            return

        for argument in required_arguments(node.args):
            if argument.arg not in given:
                self._use(
                    Fixture(self.path, argument.arg, owners, facts),
                    argument.lineno,
                    "test",
                )

    def _marks(
        self,
        marks: Sequence[ast.expr],
        owners: tuple[ClassFacts, ...],
    ) -> frozenset[str]:
        """Read pytest marks; the parameters they give a value to."""

        for name, line in strings_of_marks(marks, "usefixtures"):
            self._use(Fixture(self.path, name, owners), line, "test")

        return frozenset(
            part.strip()
            for name, _ in strings_of_marks(marks, "parametrize")
            for part in name.split(",")
        )

    def _class(
        self,
        node: ast.ClassDef,
    ) -> None:
        facts = ClassFacts(
            self.path,
            f"{self._place.prefix}{node.name}",
            node.lineno,
            has_made_init=any(map(makes_init, node.decorator_list)),
            is_remade=is_remade(node),
        )
        self.classes.append(facts)
        self._put(node.name, facts)

        before = self._enter(node.name, owner=facts)
        self._visit_all(node.decorator_list)
        self._place = replace(
            self._place,
            given=self._place.given
            | self._marks(
                [*node.decorator_list, *body_marks(node.body)],
                self._place.owners,
            ),
        )
        depth = len(self._scopes)
        self._add_type_parameters(node.type_params)
        facts.bases = tuple(self._base(base) for base in node.bases)

        for keyword in node.keywords:
            value = self._visit(keyword.value)

            if keyword.arg == "metaclass":
                facts.metaclasses = (value,)

        scope = Scope(is_class=True, methods=only_functions(node.body))
        self._open(scope, node.body)

        for name, variable in scope.names.items():
            if variable.key is None:
                variable.key = (self.path, f"{facts.qualified_name}.{name}")

        self._scopes.append(scope)
        self._visit_all(node.body)
        del self._scopes[depth:]
        self._place = before

        for name, variable in scope.names.items():
            on_self = facts.members.get(name)

            if on_self is not None:
                variable = Variable(
                    name,
                    variable.key,
                    [*variable.values, *on_self.values],
                )

            facts.members[name] = variable

    def _base(
        self,
        node: ast.expr,
    ) -> Term | None:
        if isinstance(node, ast.Subscript):
            self._annotation(node.slice)
            node = node.value

        return self._named_thing(node, "base")


def _set_receiver(
    node: FunctionNode,
    parameters: dict[str, Variable],
    owner: ClassFacts | None,
    decorators: Sequence[str],
) -> None:
    """Make the first parameter of a method stand for its object."""

    positional = [*node.args.posonlyargs, *node.args.args]

    if owner is None or not positional or "staticmethod" in decorators:
        return

    parameters[positional[0].arg].values = [
        Receiver(
            owner,
            is_class=(
                "classmethod" in decorators or node.name in _CLASS_METHODS
            ),
        ),
    ]
