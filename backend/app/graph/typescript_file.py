"""Read one TypeScript or JavaScript file into what it says of its names."""

from typing import TYPE_CHECKING

from app.graph.syntax import FileSyntax
from app.graph.typescript_declarations import DECLARATIONS
from app.graph.typescript_expressions import EXPRESSIONS
from app.graph.typescript_names import held_by, path_term, term_of, type_term
from app.graph.typescript_nodes import unwrapped
from app.graph.typescript_reader import (
    _collect_imports,
    _Declarations,
    syntax_tree,
)
from app.graph.typescript_scopes import EVERY, VALUE, Binding, Scope
from app.graph.typescript_terms import (
    ClassFacts,
    Imported,
    InstanceOf,
    Member,
    Own,
    Site,
    Term,
    TypeScriptFile,
)
from app.graph.typescript_walk import (
    NotedClass,
    NotedMember,
    Place,
    Role,
    Walk,
)

if TYPE_CHECKING:
    from tree_sitter import Node

_HANDLERS = {**EXPRESSIONS, **DECLARATIONS}

# Whose ``lazy`` renders the default export of the module it is given.
_LAZY_MODULES = frozenset({"react", "preact/compat", "solid-js"})


def read_typescript_file(
    path: str,
    text: str,
) -> TypeScriptFile:
    """Raise ``ParserUnavailable`` without the parser."""

    root = syntax_tree(path, text).root_node
    syntax = _syntax(path, root)
    imports = _import_scope(syntax)
    walk = Walk(_HANDLERS, Scope(imports, is_function=True))
    walk.run(root)
    _forget_assigned(walk)

    defined = {item.qualified_name for item in syntax.definitions}
    sites = [*_import_sites(syntax), *_sites(walk, defined)]

    return TypeScriptFile(
        syntax=syntax,
        sites=tuple(dict.fromkeys(sites)),
        exports=_exports(syntax, defined, imports),
        stars=tuple(
            dict.fromkeys(
                ref.module
                for ref in syntax.imports
                if ref.is_reexport and ref.name == "*" and ref.alias is None
            ),
        ),
        classes={
            name: _class_facts(noted[0])
            for name, noted in walk.classes.items()
            # Of two classes with one name, neither is certain.
            if len(noted) == 1
        },
        values=_values(walk.module),
    )


def _syntax(
    path: str,
    root: "Node",
) -> FileSyntax:
    """What ``read_typescript`` gives, from a tree that is there already.

    That function parses the text itself, and this file needs the tree
    too: each text is to be parsed once.
    """

    declarations = _Declarations()
    declarations.read(root)

    return FileSyntax(
        path=path,
        language="typescript",
        definitions=tuple(declarations.definitions),
        imports=_collect_imports(root),
        module_uses=(),
        exports=tuple(dict.fromkeys(declarations.exports)),
        partly_read=root.has_error,
    )


def _import_scope(
    syntax: FileSyntax,
) -> Scope:
    """The names a file imports. Its own declarations go before them."""

    scope = Scope()

    for ref in syntax.imports:
        name = ref.alias or ref.name

        if name is not None and not ref.is_reexport:
            imported = None if ref.name == "*" else ref.name
            scope.declare(
                name,
                EVERY,
                Binding(module=ref.module, imported=imported),
            )

    return scope


def _forget_assigned(
    walk: Walk,
) -> None:
    """A variable may no longer hold what it was made with."""

    for name, scope in walk.assigned:
        binding = scope.find(name, VALUE)

        if binding is not None:
            binding.built = None
            binding.module = None


def _values(
    module: Scope,
) -> dict[str, InstanceOf]:
    """The top-level variables that hold an object of a class."""

    found: dict[str, InstanceOf] = {}

    for (space, _), binding in module.declared().items():
        if space == "value" and binding.own is not None:
            held = held_by(binding)

            if held is not None:
                found[binding.own] = held

    return found


def _import_sites(
    syntax: FileSyntax,
) -> list[Site]:
    return [
        Site(
            Term(Imported(ref.module, ref.name)),
            ref.line,
            ref.line,
            "",
            "import",
        )
        for ref in syntax.imports
        if ref.name is not None and ref.name != "*"
    ]


def _sites(
    walk: Walk,
    defined: set[str],
) -> list[Site]:
    sites: list[Site] = []

    for noted in walk.noted:
        term = term_of(
            noted.node,
            noted.place.scope,
            noted.place.this,
            noted.spaces,
            noted.members,
        )

        if term is not None:
            sites.append(_site(term, noted.place, noted.role, defined))

    for used in walk.modules_used:
        if used.by is not None:
            binding = used.place.scope.find(used.by, VALUE)

            # A ``lazy`` of the project may do anything with the module.
            if binding is not None and binding.module not in _LAZY_MODULES:
                continue

        term = Term(Imported(used.module, used.name))
        sites.append(_site(term, used.place, used.role, defined))

    return sites


def _site(
    term: Term,
    place: Place,
    role: Role,
    defined: set[str],
) -> Site:
    inside = place.inside

    # What the reader does not list belongs to the definition around it.
    while inside and inside not in defined:
        inside = inside.rpartition(".")[0]

    return Site(
        term,
        role.line,
        role.end_line,
        inside,
        role.kind,
        role.builds,
    )


def _exports(
    syntax: FileSyntax,
    defined: set[str],
    imports: Scope,
) -> dict[str, Term]:
    """What each exported name is, but for those of ``export *``."""

    found: dict[str, Term] = {}

    for exported, name in syntax.exports:
        binding = imports.find(name, EVERY)

        if name in defined:
            found[exported] = Term(Own(name))

        elif binding is not None and binding.module is not None:
            found[exported] = Term(Imported(binding.module, binding.imported))

    for ref in syntax.imports:
        passed_on = ref.alias or ref.name

        if ref.is_reexport and passed_on is not None and passed_on != "*":
            imported = None if ref.name == "*" else ref.name
            found[passed_on] = Term(Imported(ref.module, imported))

    return found


def _class_facts(
    noted: NotedClass,
) -> ClassFacts:
    scope = noted.place.scope

    return ClassFacts(
        base=None if noted.base is None else path_term(noted.base, scope),
        members={
            key: Member(member.is_method, _held_by_field(member, scope))
            for key, member in noted.members.items()
        },
    )


def _held_by_field(
    member: NotedMember,
    scope: Scope,
) -> InstanceOf | None:
    of: Term | None = None

    if member.stated is not None:
        of = type_term(member.stated, scope)

    elif member.value is not None:
        value = unwrapped(member.value)

        if value.type == "new_expression":
            built = value.child_by_field_name("constructor")
            of = None if built is None else path_term(built, scope)

    # A field may be given another object later, so it is never exact.
    return None if of is None else InstanceOf(of)
