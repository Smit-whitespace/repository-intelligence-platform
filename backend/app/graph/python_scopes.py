"""Read what the names in one Python file stand for.

One walk over a file's tree notes every place where a name is used and
what this file alone says about it: which variable, parameter or import
it is, under Python's scope rules. Nothing here looks at another file, so
the result can be kept until the text changes; ``python_uses`` joins the
files of a project.

What an expression stands for is kept as a small ``Term`` instead of the
tree itself, which would take many times the memory. ``None`` in place
of a term means that nothing useful is known. Standard library only.
"""

import ast
from collections.abc import Callable, Iterable, Iterator, Sequence
from dataclasses import dataclass, field, replace
from typing import Literal

from app.graph.python_reader import parse_python, read_python_tree
from app.graph.syntax import FileSyntax, ImportRef, Unreadable
from app.graph.uses import DefinitionKey, UseKind

How = Literal["item", "slice", "element", "entered", "raised"]

_CLASS_METHODS = frozenset(
    {"__new__", "__init_subclass__", "__class_getitem__"},
)
# ``@size.setter`` above the second ``def size``.
_ACCESSORS = frozenset({"setter", "deleter", "getter"})


# Terms are compared by identity, so each one is worked out only once.


@dataclass(eq=False, slots=True)
class Variable:
    """A name in one scope, with everything that is ever put in it."""

    name: str
    # File and qualified name, for a name of the module or of a class.
    key: DefinitionKey | None = None
    values: list["Term | None"] = field(default_factory=list)


@dataclass(eq=False, slots=True)
class Unbound:
    """A name the file does not bind: a builtin, or from ``import *``."""

    path: str
    name: str


@dataclass(eq=False, slots=True)
class Imported:
    path: str
    ref: ImportRef


@dataclass(eq=False, slots=True)
class Dotted:
    """A dotted name in a string: ``patch("app.chat.service.X")``."""

    path: str
    name: str


@dataclass(eq=False, slots=True)
class Member:
    """``owner.name``"""

    owner: "Term"
    name: str


@dataclass(eq=False, slots=True)
class Call:
    function: "Term"
    arguments: tuple["Term | None", ...]


@dataclass(eq=False, slots=True)
class Part:
    """Something taken out of ``whole``; ``index`` if it is a fixed one."""

    whole: "Term"
    how: How
    index: int | None = None


@dataclass(eq=False, slots=True)
class Either:
    """``a or b``, ``a if x else b``; in an annotation ``A | B``."""

    choices: tuple["Term | None", ...]


@dataclass(eq=False, slots=True)
class Display:
    """A list, tuple or dict written out, or made by a comprehension."""

    kind: Literal["list", "tuple", "dict"]
    items: tuple["Term | None", ...]


@dataclass(eq=False, slots=True)
class Applied:
    """``base[arguments]`` in an annotation."""

    base: "Term"
    arguments: tuple["Term | None", ...]


@dataclass(eq=False, slots=True)
class Stated:
    """A value whose type is written down."""

    annotation: "Term | None"


@dataclass(eq=False, slots=True)
class Receiver:
    """``self`` or ``cls``."""

    owner: "ClassFacts"
    is_class: bool


@dataclass(eq=False, slots=True)
class Super:
    owner: "ClassFacts"


@dataclass(eq=False, slots=True)
class Fixture:
    """The test fixture that a parameter of this name receives."""

    name: str
    owners: tuple["ClassFacts", ...]
    asked_by: "FunctionFacts"


@dataclass(eq=False, slots=True)
class Nothing:
    """``None``"""


@dataclass(eq=False, slots=True)
class FunctionFacts:
    path: str
    qualified_name: str
    # More than one if the function is overloaded.
    returns: list["Term | None"] = field(default_factory=list)
    is_property: bool = False
    is_context_manager: bool = False
    is_overload: bool = False
    # The name tests ask for, if this is a fixture.
    fixture_name: str | None = None


@dataclass(eq=False, slots=True)
class ClassFacts:
    path: str
    qualified_name: str
    bases: tuple["Term | None", ...] = ()
    # Names of the class body, and those assigned to ``self``.
    members: dict[str, Variable] = field(default_factory=dict)


Term = (
    Variable
    | Unbound
    | Imported
    | Dotted
    | Member
    | Call
    | Part
    | Either
    | Display
    | Applied
    | Stated
    | Receiver
    | Super
    | Fixture
    | Nothing
    | FunctionFacts
    | ClassFacts
)


@dataclass(eq=False, slots=True)
class Site:
    """A place where a term is written."""

    term: Term
    line: int
    end_line: int
    inside: str
    kind: UseKind


@dataclass(frozen=True)
class PythonFile:
    """Everything one file's text says about names."""

    syntax: FileSyntax
    names: dict[str, Variable]  # of the module
    star_imports: tuple[ImportRef, ...]
    classes: tuple[ClassFacts, ...]
    sites: tuple[Site, ...]


def read_python_file(
    path: str,
    text: str,
) -> PythonFile:
    """Read one file; raise ``Unreadable`` if it cannot be read."""

    tree = parse_python(
        path,
        text,
    )
    walk = _Walk(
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


@dataclass(eq=False, slots=True)
class _Scope:
    names: dict[str, Variable] = field(default_factory=dict)
    is_class: bool = False


@dataclass(frozen=True, slots=True)
class _Place:
    """What encloses the code being read."""

    # The definition a use here counts for.
    inside: str = ""
    # Like ``inside``, but also names what is within a function.
    prefix: str = ""
    in_function: bool = False
    # The classes around this place, the nearest first.
    owners: tuple[ClassFacts, ...] = ()


_FunctionNode = ast.FunctionDef | ast.AsyncFunctionDef
_ComprehensionNode = (
    ast.ListComp | ast.SetComp | ast.GeneratorExp | ast.DictComp
)


class _Walk:
    """One walk over a file. ``stopped`` if a part was too deep for it."""

    def __init__(
        self,
        path: str,
    ) -> None:
        self.path = path
        self.module = _Scope()
        self.star_imports: list[ImportRef] = []
        self.classes: list[ClassFacts] = []
        self.sites: list[Site] = []
        self.stopped = False

        self._scopes = [self.module]
        self._place = _Place()

        self._readers: dict[
            type[ast.AST],
            Callable[..., Term | None],
        ] = {
            ast.FunctionDef: self._function,
            ast.AsyncFunctionDef: self._function,
            ast.ClassDef: self._class,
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
            ast.Name: self._name,
            ast.Attribute: self._attribute,
            ast.Call: self._call,
            ast.Subscript: self._subscript,
            ast.Await: self._await,
            ast.NamedExpr: self._named,
            ast.BoolOp: self._bool,
            ast.BinOp: self._binary,
            ast.IfExp: self._conditional,
            ast.Constant: self._constant,
            ast.List: self._display,
            ast.Set: self._display,
            ast.Tuple: self._display,
            ast.Dict: self._dict,
            ast.Lambda: self._lambda,
            ast.ListComp: self._comprehension,
            ast.SetComp: self._comprehension,
            ast.GeneratorExp: self._comprehension,
            ast.DictComp: self._comprehension,
        }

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

        for statement in tree.body:
            try:
                self._visit(
                    statement,
                )

            except RecursionError:
                # Only this statement is too deep. Keep what it gave.
                self.stopped = True
                self._scopes = [self.module]
                self._place = _Place()

    # --- Scopes ----------------------------------------------------------

    def _open(
        self,
        scope: _Scope,
        body: Sequence[ast.AST],
    ) -> None:
        """Make the variables of everything that ``body`` binds."""

        for name, declared in _bound_names(body):
            if declared is None:
                scope.names.setdefault(name, Variable(name))

            else:
                scope.names[name] = self._outer_variable(name, declared)

    def _outer_variable(
        self,
        name: str,
        declared: Literal["global", "nonlocal"],
    ) -> Variable:
        if declared == "nonlocal":
            for scope in reversed(self._scopes):
                if not scope.is_class and name in scope.names:
                    return scope.names[name]

        return self.module.names.setdefault(
            name,
            Variable(name, key=(self.path, name)),
        )

    def _look_up(
        self,
        name: str,
    ) -> Variable | Unbound:
        innermost = self._scopes[-1]

        for scope in reversed(self._scopes):
            # A class body's names are not visible inside its methods.
            if name in scope.names and (
                not scope.is_class or scope is innermost
            ):
                return scope.names[name]

        return Unbound(self.path, name)

    def _put(
        self,
        name: str,
        term: Term | None,
    ) -> None:
        """Note that ``term`` is put in a variable of this scope."""

        for scope in reversed(self._scopes):
            if name in scope.names:
                scope.names[name].values.append(term)

                return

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
                    None if after_star else _part(term, "item", index),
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

    # --- Statements ------------------------------------------------------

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

    def _use(
        self,
        term: Term,
        line: int,
        kind: UseKind,
        end_line: int | None = None,
    ) -> None:
        self.sites.append(
            Site(
                term,
                line,
                line if end_line is None else end_line,
                self._place.inside,
                kind,
            ),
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
            self._put(_import_name(node, alias), term)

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
        self._scopes.append(self._type_parameters(node.type_params))
        self._annotation(node.value)
        self._scopes.pop()
        self._bind(node.name, None)

    def _for(
        self,
        node: ast.For | ast.AsyncFor,
    ) -> None:
        self._bind(node.target, _part(self._visit(node.iter), "element"))
        self._visit_all(node.body)
        self._visit_all(node.orelse)

    def _with(
        self,
        node: ast.With | ast.AsyncWith,
    ) -> None:
        for item in node.items:
            term = self._visit(item.context_expr)

            if item.optional_vars is not None:
                self._bind(item.optional_vars, _part(term, "entered"))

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
            values=[_part(term, "raised")],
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

    # --- Functions and classes -------------------------------------------

    def _enter(
        self,
        name: str,
        *,
        owner: ClassFacts | None = None,
    ) -> _Place:
        """Go into a definition; returns the place to go back to."""

        before = self._place
        nested = f"{before.prefix}{name}"
        self._place = _Place(
            # Definitions inside a function are not listed on their own.
            inside=before.inside if before.in_function else nested,
            prefix=f"{nested}.",
            in_function=before.in_function or owner is None,
            owners=(owner, *before.owners) if owner else before.owners,
        )

        return before

    def _function(
        self,
        node: _FunctionNode,
    ) -> None:
        owner = self._place.owners[0] if self._scopes[-1].is_class else None
        decorators = [_last_name(item) for item in node.decorator_list]
        facts = FunctionFacts(
            self.path,
            f"{self._place.prefix}{node.name}",
            is_property=any("property" in name for name in decorators),
            is_context_manager=not {
                "contextmanager",
                "asynccontextmanager",
            }.isdisjoint(decorators),
            is_overload="overload" in decorators,
            fixture_name=_fixture_name(node),
        )
        self._put_function(node.name, facts, decorators)

        before = self._enter(node.name)
        self._visit_all(
            item
            for item, name in zip(node.decorator_list, decorators, strict=True)
            # Its own name there says nothing about who uses it.
            if name not in _ACCESSORS
        )
        self._visit_all((*node.args.defaults, *node.args.kw_defaults))
        self._scopes.append(self._type_parameters(node.type_params))

        parameters = self._parameters(node.args)
        _set_receiver(node, parameters, owner, decorators)

        if node.returns is not None:
            returned = self._annotation(node.returns)
            facts.returns.append(
                Unbound(self.path, "Self")
                if owner is not None and _returns_receiver(node)
                else returned,
            )

        self._fixtures(node, facts)

        scope = _Scope()
        self._open(scope, node.body)
        scope.names.update(parameters)
        self._scopes.append(scope)
        self._visit_all(node.body)
        del self._scopes[-2:]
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

    def _parameters(
        self,
        arguments: ast.arguments,
    ) -> dict[str, Variable]:
        found: dict[str, Variable] = {}

        for argument in _all_arguments(arguments):
            term: Term | None = None

            if argument.annotation is not None:
                term = Stated(self._annotation(argument.annotation))

                if argument is arguments.vararg:
                    term = Display("list", (term,))

                elif argument is arguments.kwarg:
                    term = Display("dict", (term,))

            found[argument.arg] = Variable(argument.arg, values=[term])

        return found

    def _type_parameters(
        self,
        parameters: Sequence[ast.type_param],
    ) -> _Scope:
        """A scope with ``T`` of ``def f[T]``; ``T`` itself is unknown."""

        names = [str(getattr(item, "name", "")) for item in parameters]
        scope = _Scope(
            {name: Variable(name, values=[None]) for name in names},
        )

        for parameter in parameters:
            if isinstance(parameter, ast.TypeVar) and parameter.bound:
                self._annotation(parameter.bound)

        return scope

    def _fixtures(
        self,
        node: _FunctionNode,
        facts: FunctionFacts,
    ) -> None:
        """What pytest passes to a test or to another fixture."""

        owners = self._place.owners

        for name, line in _strings_of(node.decorator_list, "usefixtures"):
            self._use(Fixture(name, owners, facts), line, "test")

        if facts.fixture_name is None and not node.name.startswith("test"):
            return

        given = {
            part.strip()
            for name, _ in _strings_of(node.decorator_list, "parametrize")
            for part in name.split(",")
        }

        for argument in (
            *node.args.posonlyargs,
            *node.args.args,
            *node.args.kwonlyargs,
        ):
            if argument.arg not in given:
                self._use(
                    Fixture(argument.arg, owners, facts),
                    argument.lineno,
                    "test",
                )

    def _class(
        self,
        node: ast.ClassDef,
    ) -> None:
        facts = ClassFacts(self.path, f"{self._place.prefix}{node.name}")
        self.classes.append(facts)
        self._put(node.name, facts)

        before = self._enter(node.name, owner=facts)
        self._visit_all(node.decorator_list)
        self._scopes.append(self._type_parameters(node.type_params))
        facts.bases = tuple(self._base(base) for base in node.bases)
        self._visit_all(keyword.value for keyword in node.keywords)

        scope = _Scope(is_class=True)
        self._open(scope, node.body)

        for name, variable in scope.names.items():
            if variable.key is None:
                variable.key = (self.path, f"{facts.qualified_name}.{name}")

        self._scopes.append(scope)
        self._visit_all(node.body)
        del self._scopes[-2:]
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

    # --- Expressions -----------------------------------------------------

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

        term = self._look_up(node.id)
        self._use(term, node.lineno, kind, end_line)

        return term

    def _attribute(
        self,
        node: ast.Attribute,
        kind: UseKind = "name",
        end_line: int | None = None,
    ) -> Term | None:
        owner = self._visit(node.value)

        if owner is None:
            return None

        term = Member(owner, node.attr)
        # The name is the last thing in ``a.b.c``, maybe lines below a.
        self._use(term, node.end_lineno or node.lineno, kind, end_line)

        return term

    def _call(
        self,
        node: ast.Call,
    ) -> Term | None:
        name = _last_name(node.func)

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
        if node.args and _last_name(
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
        name = _last_name(function)
        on_object = isinstance(function, ast.Attribute) and (
            name in {"setattr", "delattr"}
            or (name == "object" and _last_name(function.value) == "patch")
        )

        if not node.args or not (on_object or name == "patch"):
            return

        dotted = _string(node.args[0])

        if dotted is not None:
            if "." in dotted and name != "object":
                line = node.args[0].lineno
                self._use(Dotted(self.path, dotted), line, "test")

            return

        attribute = _string(node.args[1]) if len(node.args) > 1 else None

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
            return _part(term, "slice")

        index = (
            node.slice.value
            if isinstance(node.slice, ast.Constant)
            and isinstance(node.slice.value, int)
            else None
        )

        return _part(term, "item", index)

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
        for operand in _operands(node):
            self._visit(operand)

    def _conditional(
        self,
        node: ast.IfExp,
    ) -> Term | None:
        self._visit(node.test)

        return Either((self._visit(node.body), self._visit(node.orelse)))

    def _constant(
        self,
        node: ast.Constant,
    ) -> Term | None:
        return Nothing() if node.value is None else None

    def _display(
        self,
        node: ast.List | ast.Set | ast.Tuple,
    ) -> Term | None:
        return Display(
            "tuple" if isinstance(node, ast.Tuple) else "list",
            tuple(self._visit(element) for element in node.elts),
        )

    def _dict(
        self,
        node: ast.Dict,
    ) -> Term | None:
        self._visit_all(node.keys)

        return Display(
            "dict",
            tuple(self._visit(value) for value in node.values),
        )

    def _lambda(
        self,
        node: ast.Lambda,
    ) -> None:
        self._visit_all((*node.args.defaults, *node.args.kw_defaults))
        self._scopes.append(_Scope(self._parameters(node.args)))
        self._visit(node.body)
        self._scopes.pop()

    def _comprehension(
        self,
        node: _ComprehensionNode,
    ) -> Term | None:
        # The first iterable is evaluated in the enclosing scope.
        first = self._visit(node.generators[0].iter)
        scope = _Scope()
        self._open(scope, [item.target for item in node.generators])
        self._scopes.append(scope)

        for index, generator in enumerate(node.generators):
            source = self._visit(generator.iter) if index else first
            self._bind(generator.target, _part(source, "element"))
            self._visit_all(generator.ifs)

        if isinstance(node, ast.DictComp):
            self._visit(node.key)
            result = Display("dict", (self._visit(node.value),))

        else:
            result = Display("list", (self._visit(node.elt),))

        self._scopes.pop()

        return result

    # --- Annotations -----------------------------------------------------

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
                tuple(self._annotation(item) for item in _operands(node)),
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
        name = _last_name(node.value)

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
        )
        self._visit_all(arguments[len(types) :])

        return applied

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


def _bound_names(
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
                yield _import_name(node, alias), None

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


def _name_given_by(
    node: ast.AST,
) -> str | None:
    """The name that this node itself binds, if any."""

    if isinstance(node, ast.Name):
        return None if isinstance(node.ctx, ast.Load) else node.id

    if isinstance(node, (ast.ExceptHandler, ast.MatchAs, ast.MatchStar)):
        return node.name

    return node.rest if isinstance(node, ast.MatchMapping) else None


def _import_name(
    node: ast.Import | ast.ImportFrom,
    alias: ast.alias,
) -> str:
    """``import a.b`` binds ``a``."""

    if alias.asname or isinstance(node, ast.ImportFrom):
        return alias.asname or alias.name

    return alias.name.partition(".")[0]


def _set_receiver(
    node: _FunctionNode,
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


def _returns_receiver(
    node: _FunctionNode,
) -> bool:
    """``def f(self: T) -> T``, the older way to write ``Self``."""

    first = [*node.args.posonlyargs, *node.args.args][:1]

    return (
        bool(first)
        and isinstance(first[0].annotation, ast.Name)
        and isinstance(node.returns, ast.Name)
        and first[0].annotation.id == node.returns.id
    )


def _part(
    whole: Term | None,
    how: How,
    index: int | None = None,
) -> Term | None:
    return None if whole is None else Part(whole, how, index)


def _operands(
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


def _last_name(
    node: ast.expr,
) -> str:
    """``c`` for ``a.b.c``, called or not; "" for anything else."""

    if isinstance(node, ast.Call):
        node = node.func

    if isinstance(node, ast.Attribute):
        return node.attr

    return node.id if isinstance(node, ast.Name) else ""


def _string(
    node: ast.expr,
) -> str | None:
    """The text of a fixed string."""

    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value

    return None


def _all_arguments(
    arguments: ast.arguments,
) -> list[ast.arg]:
    return [
        *arguments.posonlyargs,
        *arguments.args,
        *arguments.kwonlyargs,
        *(item for item in (arguments.vararg, arguments.kwarg) if item),
    ]


def _fixture_name(
    node: _FunctionNode,
) -> str | None:
    """The name a pytest fixture goes by, or None if it is not one."""

    for decorator in node.decorator_list:
        if _last_name(decorator) != "fixture":
            continue

        given = [
            _string(keyword.value)
            for keyword in (
                decorator.keywords if isinstance(decorator, ast.Call) else []
            )
            if keyword.arg == "name"
        ]

        return given[0] if given else node.name

    return None


def _strings_of(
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
            or _last_name(decorator) != name
            or any(item.arg == "indirect" for item in decorator.keywords)
        ):
            continue

        first_only = name == "parametrize"

        for argument in decorator.args[:1] if first_only else decorator.args:
            items = (
                argument.elts
                if isinstance(argument, (ast.Tuple, ast.List))
                else [argument]
            )

            for item in items:
                text = _string(item)

                if text is not None:
                    found.append((text, item.lineno))

    return found
