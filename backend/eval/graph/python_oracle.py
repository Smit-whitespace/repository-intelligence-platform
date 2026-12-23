"""Ask mypy who uses which Python definition.

mypy checks the whole project and keeps its trees. Every name and member in
them is looked up: names as mypy resolved them, members in the type mypy gave
the object. The project's own mypy configuration is used, but its plugins are
not loaded, since they could be code of the project.

A place has the line that the graph gives it: the line where the last name of
``a.b.c`` ends. Not counted, as in the graph: a name that is only given a
value, and ``size`` in ``@size.setter``. Types are no expressions for mypy, so
it says nothing of annotations, nor of imports and strings.

What the graph should have a definition of is read from the text with ``ast``.
All else that is used is a variable, a field, local, or made by Python.
"""

import ast
import sys
import tempfile
import warnings
from collections.abc import Iterable, Iterator
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path, PurePosixPath

from mypy import build, nodes, types
from mypy.config_parser import parse_config_file
from mypy.errors import CompileError
from mypy.modulefinder import BuildSource
from mypy.options import Options
from mypy.patterns import Pattern

from app.graph.uses import DefinitionKey
from eval.graph.compare import VARIABLE, Answer, Kind, Place, ToolMissing

_CONFIGURATIONS = ("mypy.ini", ".mypy.ini", "pyproject.toml", "setup.cfg")
_LOCAL = "local definition"
_ACCESSORS = frozenset({"setter", "deleter", "getter"})


def python_answer(root: Path, files: Iterable[str]) -> Answer:
    """Every use in ``files`` of what those files define."""

    modules, starts = _modules(root, files)
    written = {path: _written(root, path) for path in modules.values()}
    found = _Uses(modules, written)

    # mypy keeps its cache here, never in the repository.
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as cache:
        result = _build(root, modules, starts, cache)

    read = {module: result.files[module] for module in modules if module in result.files}

    for module, tree in read.items():
        found.read(modules[module], tree, result.types)

    return Answer(
        places=found.places,
        interface_methods=frozenset(found.interface_methods),
        files=frozenset(modules[module] for module in read),
        unknown=frozenset(found.unknown),
        classes=frozenset(
            (path, name)
            for path, kinds in written.items()
            for name, kind in kinds.items()
            if kind == "class"
        ),
    )


def _modules(root: Path, files: Iterable[str]) -> tuple[dict[str, str], list[str]]:
    """The files by module name, and the folders that imports start from.

    Imports start from the folder around the outermost package, and folders
    below it need no ``__init__.py``. A file elsewhere is a script beside its
    own folder. Of two files with one name mypy can read only the first.
    """

    known = sorted(files)
    packages = {str(PurePosixPath(path).parent) for path in known if path.endswith("__init__.py")}
    starts = {
        str(PurePosixPath(package).parent)
        for package in packages
        if str(PurePosixPath(package).parent) not in packages
    }
    found: dict[str, str] = {}

    for path in known:
        # From the outermost folder to the file's own.
        around = [str(folder) for folder in reversed(PurePosixPath(path).parents)]
        start = next((folder for folder in around if folder in starts), around[-1])
        parts = PurePosixPath(path).relative_to(start).with_suffix("").parts
        name = ".".join(parts).removesuffix(".__init__")

        if all(part.isidentifier() for part in name.split(".")):
            found.setdefault(name, path)

    return found, [str(root / start) for start in sorted(starts)]


def _build(
    root: Path, modules: dict[str, str], starts: list[str], cache: str
) -> build.BuildResult:
    options = Options()

    for name in _CONFIGURATIONS:
        if (root / name).is_file():
            parse_config_file(options, lambda: None, str(root / name), StringIO(), StringIO())
            break

    options.plugins = []
    options.report_dirs = {}
    options.junit_xml = None
    options.python_executable = sys.executable
    options.cache_dir = cache
    options.incremental = True
    options.preserve_asts = True
    options.export_types = True
    options.check_untyped_defs = True
    options.ignore_missing_imports = True
    options.namespace_packages = True
    options.explicit_package_bases = True
    options.mypy_path = [*starts, *options.mypy_path]
    sources = [BuildSource(str(root / path), module) for module, path in modules.items()]

    try:
        # mypy reports its own errors to the terminal, whatever it is given.
        with redirect_stdout(StringIO()), redirect_stderr(StringIO()):
            return build.build(sources, options, stdout=StringIO(), stderr=StringIO())
    except CompileError as error:
        # The first message may quote code; where it is says enough.
        place = error.messages[0].partition(": error")[0] if error.messages else "no message"
        raise ToolMissing(f"mypy stopped at {place}") from None
    except (Exception, SystemExit) as error:
        # Such as SystemExit for a folder with a typing.py of its own.
        raise ToolMissing(f"mypy stopped with an internal {type(error).__name__}") from None


def _written(root: Path, path: str) -> dict[str, Kind]:
    """The classes, functions and methods in a file, but for local ones."""

    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            tree = ast.parse((root / path).read_bytes())
    except (SyntaxError, ValueError, RecursionError, MemoryError, OSError) as error:
        # Not its message, which may quote code.
        raise ToolMissing(f"{path} could not be parsed ({type(error).__name__})") from None

    waiting: list[tuple[ast.AST, str]] = [(tree, "")]
    found: dict[str, Kind] = {}

    while waiting:
        node, prefix = waiting.pop()

        for child in ast.iter_child_nodes(node):
            if isinstance(child, ast.ClassDef):
                found[prefix + child.name] = "class"
                waiting.append((child, f"{prefix}{child.name}."))
            elif isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                found.setdefault(prefix + child.name, "method" if prefix else "function")
            elif not isinstance(child, ast.expr):
                # ``if``, ``try`` and the like open no scope.
                waiting.append((child, prefix))

    return found


class _Uses:
    """Walks mypy's trees and notes what each name stands for.

    mypy's own visitors are compiled, and Python classes can't extend them.
    """

    def __init__(self, modules: dict[str, str], written: dict[str, dict[str, Kind]]) -> None:
        self._modules = modules
        self._written = written
        self._path = ""
        self._types: dict[nodes.Expression, types.Type] = {}
        self.places: dict[Place, str] = {}
        self.interface_methods: set[DefinitionKey] = set()
        self.unknown: set[tuple[str, int, str]] = set()

    def read(
        self,
        path: str,
        tree: nodes.MypyFile,
        known: dict[nodes.Expression, types.Type],
    ) -> None:
        self._path = path
        self._types = known
        waiting: list[object] = [tree.defs]

        while waiting:
            item = waiting.pop()

            if isinstance(item, (list, tuple)):
                waiting.extend(item)
            elif isinstance(item, (nodes.Node, Pattern)):
                self._note_node(item)
                waiting.extend(_parts_of(item))

    def _note_node(self, node: nodes.Node) -> None:
        if (
            isinstance(node, nodes.NameExpr)
            and node.kind == nodes.LDEF
            and _is_function(node.node)
        ):
            # Its full name may be that of a method: in a method of ``Shop``
            # mypy calls a function ``open`` ``Shop.open``.
            self.places[(self._path, f"<local>.{node.name}"), self._path, node.line] = _LOCAL
        elif isinstance(node, nodes.NameExpr):
            self._note(node.fullname, node.line, node.node)
        elif isinstance(node, nodes.MemberExpr):
            self._note_access(node)
        elif isinstance(node, nodes.SuperExpr):
            self._note_super(node)
        elif isinstance(node, nodes.CallExpr) and not isinstance(node.analyzed, nodes.CastExpr):
            line = _line(node.callee)

            for made in _made(self._types.get(node.callee)):
                self._note(made.fullname, line, made)
                self._note_member(made, "__init__", line)

    def _note(
        self, fullname: str, line: int, node: nodes.SymbolNode | None
    ) -> DefinitionKey | None:
        """Note a use of ``app.shop.Shop.open``, if it is in the project."""

        module = fullname

        while module not in self._modules:
            module = module.rpartition(".")[0]

            if not module:
                return None

        name = fullname[len(module) + 1 :]

        if not name:
            return None

        key = (self._modules[module], name)
        self.places[key, self._path, line] = self._what(key, node)

        return key

    def _what(self, key: DefinitionKey, node: nodes.SymbolNode | None) -> str:
        """The kind of a definition, or what else it is."""

        path, name = key
        kind = self._written[path].get(name)

        if kind is not None:
            return kind

        if "@" in name:
            # ``Shop@12``: a class in the function around line 12.
            return _LOCAL

        if _is_function(node):
            return "generated constructor" if name.endswith(".__init__") else "generated method"

        return "field" if "." in name else VARIABLE

    def _note_member(self, owner: nodes.TypeInfo, name: str, line: int) -> None:
        """Note a member at the class that holds it, maybe a base."""

        holder = owner.get_containing_type_info(name)

        if holder is None:
            return

        member = holder.names[name].node
        key = self._note(f"{holder.fullname}.{name}", line, member)

        if key is not None and holder.is_protocol and _is_function(member):
            self.interface_methods.add(key)

    def _note_access(self, node: nodes.MemberExpr) -> None:
        given = self._types.get(node.expr)
        owners = list(_classes(given))

        if isinstance(node.expr, nodes.RefExpr) and isinstance(node.expr.node, nodes.TypeInfo):
            owners = [node.expr.node]

        for owner in owners:
            self._note_member(owner, node.name, _line(node))

            if owner.get(node.name) is None and _has_unknown_base(owner):
                self.unknown.add((self._path, _line(node), node.name))

        if owners:
            return

        if node.node is not None and node.fullname:
            self._note(node.fullname, _line(node), node.node)
        elif given is None or any(isinstance(part, types.AnyType) for part in _parts(given)):
            self.unknown.add((self._path, _line(node), node.name))

    def _note_super(self, node: nodes.SuperExpr) -> None:
        for owner in node.info.mro[1:] if node.info else []:
            if node.name in owner.names:
                self._note_member(owner, node.name, _line(node))
                return

        if node.info and _has_unknown_base(node.info):
            self.unknown.add((self._path, _line(node), node.name))


# mypy names the parts of most nodes in ``__match_args__``. These are the
# parts of the patterns in ``match``, without the names they set.
_PATTERN_PARTS = (
    "pattern",
    "patterns",
    "expr",
    "keys",
    "values",
    "class_ref",
    "positionals",
    "keyword_values",
)


def _parts_of(node: nodes.Node | Pattern) -> list[object]:
    """What to read inside a node: no types, and no names being set."""

    match node:
        case nodes.NameExpr() | nodes.TypeAliasStmt():
            return []
        case nodes.MemberExpr():
            # Not its ``node``: that is a definition, maybe of another file.
            return [node.expr]
        case nodes.OverloadedFuncDef():
            return [node.items, node.impl]
        case nodes.Decorator():
            return [
                node.func,
                *(item for item in node.original_decorators if not _is_accessor(item)),
            ]
        case nodes.ClassDef():
            bases = [*node.base_type_exprs, *node.removed_base_type_exprs]

            return [
                node.decorators,
                # In ``Base[Item]`` the item is a type.
                [base.base if isinstance(base, nodes.IndexExpr) else base for base in bases],
                node.metaclass,
                list(node.keywords.values()),
                node.defs,
            ]
        case nodes.CallExpr(analyzed=nodes.CastExpr() as cast):
            # The first argument is a type.
            return [node.callee, cast.expr]
        case nodes.AssignmentStmt():
            return [node.rvalue, *map(_not_set, node.lvalues)]
        case nodes.OperatorAssignmentStmt():
            return [node.rvalue, _not_set(node.lvalue)]
        case nodes.AssignmentExpr():
            return [node.value]
        case nodes.DelStmt():
            return [_not_set(node.expr)]
        case nodes.ForStmt():
            return [_not_set(node.index), node.expr, node.body, node.else_body]
        case nodes.WithStmt():
            return [node.expr, *map(_not_set, node.target), node.body]
        case nodes.TryStmt():
            return [node.body, node.types, node.handlers, node.else_body, node.finally_body]
        case nodes.GeneratorExpr():
            return [node.left_expr, node.sequences, node.condlists]
        case nodes.DictionaryComprehension():
            return [node.key, node.value, node.sequences, node.condlists]
        case nodes.Var() | nodes.TypeAlias() | nodes.TypeInfo() | nodes.MypyFile():
            return []

    names = _PATTERN_PARTS if isinstance(node, Pattern) else getattr(node, "__match_args__", ())

    return [getattr(node, name, None) for name in names]


def _not_set(target: nodes.Node | None) -> list[object]:
    """What is used in the target of an assignment, not the names it sets."""

    if isinstance(target, (nodes.TupleExpr, nodes.ListExpr)):
        return [_not_set(item) for item in target.items]

    if isinstance(target, nodes.StarExpr):
        return _not_set(target.expr)

    return [] if isinstance(target, nodes.NameExpr) else [target]


def _is_accessor(decorator: nodes.Expression) -> bool:
    return isinstance(decorator, nodes.MemberExpr) and decorator.name in _ACCESSORS


def _line(node: nodes.Expression) -> int:
    """The line of the last name in ``a.b.c``."""

    return node.line if isinstance(node, nodes.NameExpr) else node.end_line or node.line


def _is_function(node: nodes.SymbolNode | None) -> bool:
    return isinstance(node, (nodes.FuncDef, nodes.OverloadedFuncDef, nodes.Decorator))


def _has_unknown_base(owner: nodes.TypeInfo) -> bool:
    return any(base.fallback_to_any for base in owner.mro)


def _parts(given: types.Type | None) -> Iterator[types.ProperType]:
    """A type without its aliases; each part of a union."""

    if given is None:
        return

    proper = types.get_proper_type(given)

    if isinstance(proper, types.UnionType):
        for item in proper.items:
            yield from _parts(item)
    elif isinstance(proper, types.TypeVarType):
        yield from _parts(proper.upper_bound)
    else:
        yield proper


def _classes(given: types.Type | None) -> Iterator[nodes.TypeInfo]:
    """The classes in which a member of such an object is looked up."""

    for part in _parts(given):
        if isinstance(part, types.Instance):
            yield part.type
        elif isinstance(part, types.TupleType):
            yield part.partial_fallback.type
        elif isinstance(part, (types.TypedDictType, types.LiteralType)):
            yield part.fallback.type
        else:
            yield from _made(part)


def _made(given: types.Type | None) -> Iterator[nodes.TypeInfo]:
    """The classes that calling such an object makes an object of."""

    for part in _parts(given):
        if isinstance(part, types.TypeType):
            yield from (item.type for item in _parts(part.item) if isinstance(item, types.Instance))
        elif isinstance(part, types.FunctionLike) and part.is_type_obj():
            yield part.type_object()
