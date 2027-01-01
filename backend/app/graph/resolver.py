"""Follow an import to a file of the project.

Nothing is imported or run: a name is looked up in the list of the
project's paths. Light: the commit hook loads this file.

Modules are found in ``python_modules.py``; TypeScript imports are in
``typescript_paths.py``. For Python it does what Python would do, as far
as the text shows it. Known limits:

- An import inside a function of an ``__init__.py`` counts as passing
  the name on.
- ``import *`` is followed from an ``__init__.py`` to a module that has
  the name, but not on through another ``import *`` in an ordinary module.
- A relative import above the top-level package, which Python refuses,
  still gives an edge if there is such a file.
- A folder without ``__init__.py`` may hold scripts or be a package. It
  is searched, so ``import redis`` beside a ``redis.py`` there is taken
  for that file, even if the installed package is meant.
- A name that an ``__init__.py`` binds more than once: every import of it
  is followed, as in a try/except, though Python keeps the last one. A
  definition or ``import *`` beside such an import is not looked at.
- A folder without ``__init__.py`` in the file's own project, and a
  package of that name outside it: the own folder is tried first, though
  Python takes the package if both are on its path.
- The imports of an ``__init__.py`` are looked up from its own folders,
  while Python uses one path for the whole program.
- ``import a.b as x`` is the module a.b, even if a/__init__.py gives the
  name ``b`` to something else.
"""

from collections.abc import Callable, Collection, Iterator
from dataclasses import dataclass

from app.graph.aliases import Aliases
from app.graph.edges import ImportEdge, NotFollowed, Resolved, in_order
from app.graph.python_modules import Miss, Modules, PythonModule, is_init
from app.graph.star_groups import StarGroups
from app.graph.syntax import FileSyntax, ImportRef, bound_name
from app.graph.typescript_paths import TypeScriptImports

__all__ = ["ImportEdge", "NotFollowed", "Resolved", "Resolver"]

_MAX_STEPS = 8


class Resolver:
    """Follow the imports of the files in one version of a project.

    ``read`` gives a file's syntax, or None if it cannot be read. It is
    asked only for files that may pass a name on, and once per path.
    Without ``aliases``, a TypeScript import that is not relative counts
    as an installed package.
    """

    def __init__(
        self,
        paths: Collection[str],
        read: Callable[[str], FileSyntax | None],
        aliases: Aliases | None = None,
    ) -> None:
        self._python = _PythonImports(
            paths,
            read,
        )
        self._typescript = TypeScriptImports(
            paths,
            read,
            aliases or Aliases({}),
        )

    def resolve(
        self,
        syntax: FileSyntax,
    ) -> Resolved:
        if syntax.language == "typescript":
            return self._typescript.resolve(
                syntax,
            )

        return self._python.resolve(
            syntax,
        )


# A module, or the file that defines a class, function or value.
_Value = PythonModule | str


@dataclass(frozen=True)
class _Named:
    """What a name in a module stands for; no values if it has none."""

    values: tuple[_Value, ...]
    # The __init__.py that binds the name, if one does.
    passed_on_by: str | None = None

    def files(
        self,
    ) -> set[str]:
        files = {self.passed_on_by} | {
            value.file if isinstance(value, PythonModule) else value
            for value in self.values
        }

        return {file for file in files if file is not None}


class _PassedOn(Modules):
    """What a name in a module is, also where a package passes it on."""

    def __init__(
        self,
        paths: Collection[str],
        read: Callable[[str], FileSyntax | None],
    ) -> None:
        super().__init__(paths)
        self._read_file = read
        self._readings: dict[str, FileSyntax | None] = {}
        self._starred = StarGroups(self._star_targets, self._names_in)

    def _named(
        self,
        module: PythonModule,
        name: str,
        steps: int,
        seen: set[tuple[str, str]],
    ) -> _Named:
        """What ``name`` in a module is; ``seen`` ends a circle."""

        file = module.file

        if file is not None and is_init(file):
            bound = self._bound(file, name, steps, seen)

            if bound:
                # Without repeats: each is followed on its own.
                return _Named(tuple(dict.fromkeys(bound)), file)

        child = self._child(module.folders, name)

        if child is not None:
            return _Named((child,))

        # An ordinary module is not read: it has the name, or passes on
        # a name in a way that is not followed.
        if file is not None and not is_init(file):
            return _Named((file,))

        return _Named(())

    def _bound(
        self,
        file: str,
        name: str,
        steps: int,
        seen: set[tuple[str, str]],
    ) -> list[_Value]:
        """What an __init__.py itself makes of a name; empty if nothing."""

        if (file, name) in seen:
            return []

        if not steps:
            return [file]

        seen.add((file, name))
        syntax = self._read(file)

        if syntax is None:
            return []

        imports = syntax.lookup.imports.named.get(name)

        if imports:
            return [
                value
                for ref in imports
                for value in self._binding(file, ref, steps - 1, seen)
            ] or [file]

        if name in syntax.lookup.definitions:
            return [file]

        if name.startswith("_"):
            return []

        return [
            value
            for ref in self._stars_with(file, name)
            for value in self._from_star(file, ref, name, steps - 1, seen)
        ]

    def _binding(
        self,
        path: str,
        ref: ImportRef,
        steps: int,
        seen: set[tuple[str, str]],
    ) -> tuple[_Value, ...]:
        """What the name that an import binds stands for."""

        parts = _module_parts(ref)

        if ref.name is None and ref.alias is None:
            # ``import a.b`` binds ``a``.
            parts = parts[:1]

        module = self._module(path, ref.level, parts)

        if isinstance(module, Miss):
            return ()

        if ref.name is None:
            return (module,)

        named = self._named(module, ref.name, steps, seen)

        if named.values or module.file is None:
            return named.values

        return (module.file,)

    def _stars_with(
        self,
        path: str,
        name: str,
    ) -> list[ImportRef]:
        """The ``import *`` of a file that may bring a name, in order."""

        group = self._starred.of(path) or {}

        return [
            ref
            for _, ref in sorted(
                (group[file] for file in self._starred.holders(path, name)),
                key=lambda item: item[0],
            )
        ]

    def _star_targets(
        self,
        path: str,
    ) -> dict[str, tuple[int, ImportRef]]:
        """Each file that an ``import *`` leads to, by the first that does."""

        syntax = self._read(path)
        found: dict[str, tuple[int, ImportRef]] = {}

        for item in enumerate(syntax.lookup.imports.stars if syntax else ()):
            module = self._module(path, item[1].level, _module_parts(item[1]))

            if not isinstance(module, Miss) and module.file is not None:
                found.setdefault(module.file, item)

        return found

    def _names_in(
        self,
        path: str,
    ) -> Collection[str] | None:
        """None for a package that has names by an ``import *`` of its own."""

        syntax = self._read(path)

        if syntax is None:
            return ()

        if is_init(path) and syntax.lookup.imports.stars:
            return None

        return [*syntax.lookup.definitions, *syntax.lookup.imports.named]

    def _from_star(
        self,
        path: str,
        ref: ImportRef,
        name: str,
        steps: int,
        seen: set[tuple[str, str]],
    ) -> list[_Value]:
        """What ``from .x import *`` makes of a name; only a sure answer."""

        module = self._module(path, ref.level, _module_parts(ref))

        if isinstance(module, Miss) or module.file is None:
            return []

        if is_init(module.file):
            # Out of steps, nobody looked whether it has the name at all.
            return self._bound(module.file, name, steps, seen) if steps else []

        syntax = self._read(module.file)

        if syntax is not None and (
            name in syntax.lookup.definitions
            or name in syntax.lookup.imports.named
        ):
            return [module.file]

        return []

    def _read(
        self,
        path: str,
    ) -> FileSyntax | None:
        if path not in self._readings:
            self._readings[path] = self._read_file(path)

        return self._readings[path]


class _PythonImports(_PassedOn):
    """The import statements of a file, and the uses of what they bind."""

    def resolve(
        self,
        syntax: FileSyntax,
    ) -> Resolved:
        path = syntax.path
        edges: set[ImportEdge] = set()
        # A dict keeps the order of the source and drops repeats.
        not_followed: dict[NotFollowed, None] = {}

        for ref in syntax.imports:
            targets = self._imported_files(path, ref)

            if targets is Miss.MISSING:
                not_followed[
                    NotFollowed(path, ref.line, _as_written(ref))
                ] = None

            elif not isinstance(targets, Miss):
                edges.update(
                    ImportEdge(path, target, ref.name, ref.line, ref.end_line)
                    for target in targets
                    if target != path
                )

        # A use such as ``models.X`` says nothing new when an import
        # statement already leads to that file.
        imported = {path, *(edge.target for edge in edges)}

        edges.update(
            edge
            for edge in self._used_modules(syntax)
            if edge.target not in imported
        )

        return Resolved(
            edges=in_order(edges),
            not_followed=tuple(not_followed),
        )

    def _imported_files(
        self,
        path: str,
        ref: ImportRef,
    ) -> set[str] | Miss:
        """The files one import statement reaches."""

        module = self._module(path, ref.level, _module_parts(ref))

        if isinstance(module, Miss):
            return module

        own = set() if module.file is None else {module.file}

        if ref.name is None or ref.name == "*":
            return own

        # Inside a/__init__.py, ``from a import b`` means the submodule.
        named = self._named(module, ref.name, _MAX_STEPS, {(path, ref.name)})

        if named.values:
            return named.files()

        if not own or (ref.level and module.file == path):
            return Miss.MISSING

        return own

    def _used_modules(
        self,
        syntax: FileSyntax,
    ) -> Iterator[ImportEdge]:
        """Edges of dotted uses: ``indexing.indexer.X``."""

        imports: dict[str, list[ImportRef]] = {}

        for ref in syntax.imports:
            bound = bound_name(ref)

            if bound is not None:
                imports.setdefault(bound, []).append(ref)

        # The same use is often repeated all over a file.
        known: dict[str, set[tuple[str, str | None]]] = {}

        for use, line in syntax.module_uses:
            if use not in known:
                bound, *attributes = use.split(".")

                known[use] = {
                    found
                    for ref in imports.get(bound, ())
                    for value, rest in self._start(
                        syntax.path,
                        ref,
                        attributes,
                    )
                    for found in self._used_files(value, rest)
                }

            for target, name in known[use]:
                yield ImportEdge(syntax.path, target, name, line, line)

    def _start(
        self,
        path: str,
        ref: ImportRef,
        attributes: list[str],
    ) -> list[tuple[_Value, list[str]]]:
        """What a dotted use starts from, and the attributes left."""

        if ref.name is None and ref.alias is None:
            # ``import a.b`` also makes ``b`` an attribute of ``a``, so
            # ``a.b`` is that module, whatever a/__init__.py calls b.
            parts = _module_parts(ref)
            shared = 1

            for part, attribute in zip(parts[1:], attributes, strict=False):
                if part != attribute:
                    break

                shared += 1

            module = self._module(path, 0, parts[:shared])

            if isinstance(module, Miss):
                return []

            return [(module, attributes[shared - 1 :])]

        seen = {(path, bound_name(ref) or "")}

        return [
            (value, attributes)
            for value in self._binding(path, ref, _MAX_STEPS, seen)
        ]

    def _used_files(
        self,
        value: _Value,
        attributes: list[str],
    ) -> set[tuple[str, str | None]]:
        """The deepest files ``value.a.b`` names, with the name used there.

        The name is None where the module itself is used.
        """

        # Of a class or value, nothing leads to another file.
        if isinstance(value, str):
            return set()

        if not attributes:
            return set() if value.file is None else {(value.file, None)}

        name, *rest = attributes
        named = self._named(value, name, _MAX_STEPS, set())

        if not named.values:
            return set() if value.file is None else {(value.file, name)}

        modules = [item for item in named.values if isinstance(item, PythonModule)]
        found: set[tuple[str, str | None]] = set()

        for module in modules:
            found |= self._used_files(module, rest)

        if len(modules) < len(named.values):
            found |= {
                (file, name)
                for file in (named.passed_on_by, *named.values)
                if isinstance(file, str)
            }

        return found


def _module_parts(
    ref: ImportRef,
) -> tuple[str, ...]:
    return tuple(ref.module.split(".")) if ref.module else ()


def _as_written(
    ref: ImportRef,
) -> str:
    alias = f" as {ref.alias}" if ref.alias else ""

    if ref.name is None:
        return f"import {ref.module}{alias}"

    return f"from {'.' * ref.level}{ref.module} import {ref.name}{alias}"
