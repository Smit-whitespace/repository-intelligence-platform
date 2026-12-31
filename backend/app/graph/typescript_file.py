"""Read one TypeScript or JavaScript file into what it says of its names."""

from collections.abc import Collection

from app.graph.syntax import FileSyntax
from app.graph.typescript_branches import BRANCHES
from app.graph.typescript_declarations import DECLARATIONS
from app.graph.typescript_expressions import EXPRESSIONS
from app.graph.typescript_names import held_by, path_term, term_of, type_term
from app.graph.typescript_nodes import maker_of
from app.graph.typescript_reader import read_typescript_tree, syntax_tree
from app.graph.typescript_scopes import (
    CLASS,
    EVERY,
    VALUE,
    Binding,
    Scope,
    Space,
)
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

_HANDLERS = {**EXPRESSIONS, **BRANCHES, **DECLARATIONS}

# Whose ``lazy`` renders the default export of the module it is given.
_LAZY_MODULES = frozenset({"react", "preact/compat", "solid-js"})


def read_typescript_file(
    path: str,
    text: str,
) -> TypeScriptFile:
    """Raise ``ParserUnavailable`` without the parser."""

    tree = syntax_tree(path, text)
    syntax = read_typescript_tree(path, tree)
    imports = _import_scope(syntax)
    walk = Walk(_HANDLERS, Scope(imports, is_function=True))
    walk.run(tree.root_node)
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
        constants=frozenset(
            binding.own
            for binding in walk.module.declared().values()
            if binding.own is not None and binding.is_constant
        ),
        spaces=_spaces(syntax, walk.module),
        replaced=frozenset(walk.replaced),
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


def _spaces(
    syntax: FileSyntax,
    module: Scope,
) -> dict[str, Collection[Space]]:
    """Whether the definitions are values, types or namespaces."""

    found: dict[str, Collection[Space]] = {}

    for item in syntax.definitions:
        if "." in item.qualified_name:
            found[item.qualified_name] = VALUE

        elif item.name == "default":
            found["default"] = CLASS if item.kind == "class" else VALUE

    for (space, _), binding in module.declared().items():
        if binding.own is not None:
            found[binding.own] = (*found.get(binding.own, ()), space)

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
            sites.append(
                _site(term, noted.place, noted.role, noted.spaces, defined),
            )

    for used in walk.modules_used:
        if used.by is not None:
            binding = used.place.scope.find(used.by, VALUE)

            # A ``lazy`` of the project may do anything with the module.
            if binding is not None and binding.module not in _LAZY_MODULES:
                continue

        term = Term(Imported(used.module, used.name), used.members)
        sites.append(
            _site(term, used.place, used.role, used.spaces, defined),
        )

    return sites


def _site(
    term: Term,
    place: Place,
    role: Role,
    spaces: Collection[Space],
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
        spaces,
        role.call,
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
        has_base=noted.has_base,
        members={
            key: Member(member.is_method, _held_by_field(member, scope))
            for key, member in noted.members.items()
        },
    )


def _held_by_field(
    member: NotedMember,
    scope: Scope,
) -> InstanceOf | None:
    stated, built = member.stated, None

    if stated is None and member.value is not None:
        stated, built = maker_of(member.value)

    of = None if stated is None else type_term(stated, scope)

    if built is not None:
        of = path_term(built, scope)

    # A field may be given another object later, so it is never exact.
    return (
        None
        if of is None
        else InstanceOf(of, named_as="type" if built is None else "value")
    )
