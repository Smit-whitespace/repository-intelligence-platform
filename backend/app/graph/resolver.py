"""Follow an import to a file of the project.

Nothing is imported or run: a name is looked up in the list of the
project's paths. Standard library only: the commit hook loads this file.

It does what Python would do, as far as the text shows it. Known limits:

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

import sys
from collections.abc import Callable, Collection, Iterable, Iterator
from dataclasses import dataclass
from enum import Enum

from app.graph.syntax import FileSyntax, ImportRef

_INIT = "__init__.py"
_PROJECT_FILES = frozenset({"pyproject.toml", "setup.py"})
_MAX_STEPS = 8


@dataclass(frozen=True)
class ImportEdge:
    """An import in ``path`` that reaches the project file ``target``."""

    path: str
    target: str
    name: str | None
    line: int
    end_line: int


@dataclass(frozen=True)
class NotFollowed:
    """An import that could not be followed, or a file that could not be read."""

    path: str
    line: int
    what: str
    """The import as written, or why the file was not read."""


@dataclass(frozen=True)
class Resolved:
    edges: tuple[ImportEdge, ...]
    not_followed: tuple[NotFollowed, ...]


class Resolver:
    """Follow the imports of the files in one version of a project.

    ``read`` gives a file's syntax, or None if it cannot be read. It is
    asked only for files that may pass a name on, and once per path.
    """

    def __init__(
        self,
        paths: Collection[str],
        read: Callable[[str], FileSyntax | None],
    ) -> None:
        self._python = _PythonImports(
            paths,
            read,
        )

    def resolve(
        self,
        syntax: FileSyntax,
    ) -> Resolved:
        if syntax.language != "python":
            raise ValueError(f"cannot follow {syntax.language} imports")

        return self._python.resolve(
            syntax,
        )


@dataclass(frozen=True)
class _Module:
    """What a dotted name stands for, as Python sees it."""

    # None for folders without __init__.py.
    file: str | None
    # Where its submodules are; empty for an ordinary module.
    folders: tuple[str, ...]


# A module, or the file that defines a class, function or value.
_Value = _Module | str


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
            value.file if isinstance(value, _Module) else value
            for value in self.values
        }

        return {file for file in files if file is not None}


class _Miss(Enum):
    OUTSIDE = "not part of the project"
    MISSING = "part of the project, but no such module"


class _PythonImports:
    def __init__(
        self,
        paths: Collection[str],
        read: Callable[[str], FileSyntax | None],
    ) -> None:
        self._files = frozenset(
            path for path in paths if path.endswith(".py")
        )
        self._read_file = read
        self._readings: dict[str, FileSyntax | None] = {}

        # Every folder with a Python file somewhere below it.
        self._folders: set[str] = set()
        # Name of a module or folder -> the folders that hold it. Most
        # names are in none, so an installed package costs one lookup.
        self._holders: dict[str, set[str]] = {}

        for path in self._files:
            self._add(path)

        self._projects = {
            _parent(path)
            for path in paths
            if path.rpartition("/")[2] in _PROJECT_FILES
        }

        # Answers that are asked for again and again.
        self._own_groups: dict[str, list[list[str]]] = {}
        self._other_groups: dict[str, list[tuple[str, list[str]]]] = {}
        self._modules: dict[
            tuple[str, tuple[str, ...]],
            _Module | _Miss,
        ] = {}

    def _add(
        self,
        path: str,
    ) -> None:
        folder, _, file_name = path.rpartition("/")

        self._holders.setdefault(
            file_name.removesuffix(".py"),
            set(),
        ).add(folder)

        while folder and folder not in self._folders:
            self._folders.add(folder)

            parent, _, name = folder.rpartition("/")
            self._holders.setdefault(name, set()).add(parent)
            folder = parent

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

            if targets is _Miss.MISSING:
                not_followed[
                    NotFollowed(path, ref.line, _as_written(ref))
                ] = None

            elif not isinstance(targets, _Miss):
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
            edges=tuple(
                sorted(
                    edges,
                    key=lambda edge: (
                        edge.line,
                        edge.target,
                        edge.name or "",
                        edge.end_line,
                    ),
                ),
            ),
            not_followed=tuple(not_followed),
        )

    def _imported_files(
        self,
        path: str,
        ref: ImportRef,
    ) -> set[str] | _Miss:
        """The files one import statement reaches."""

        module = self._module(path, ref.level, _module_parts(ref))

        if isinstance(module, _Miss):
            return module

        own = set() if module.file is None else {module.file}

        if ref.name is None or ref.name == "*":
            return own

        # Inside a/__init__.py, ``from a import b`` means the submodule.
        named = self._named(module, ref.name, _MAX_STEPS, {(path, ref.name)})

        if named.values:
            return named.files()

        if not own or (ref.level and module.file == path):
            return _Miss.MISSING

        return own

    def _used_modules(
        self,
        syntax: FileSyntax,
    ) -> Iterator[ImportEdge]:
        """Edges of dotted uses: ``indexing.indexer.X``."""

        imports: dict[str, list[ImportRef]] = {}

        for ref in syntax.imports:
            bound = _bound_name(ref)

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

            if isinstance(module, _Miss):
                return []

            return [(module, attributes[shared - 1 :])]

        seen = {(path, _bound_name(ref) or "")}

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

        modules = [item for item in named.values if isinstance(item, _Module)]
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

    def _module(
        self,
        path: str,
        level: int,
        parts: tuple[str, ...],
    ) -> _Module | _Miss:
        """Look a module up as the file ``path`` would."""

        folder = _parent(path)

        if level:
            base = _parent_above(path, level)

            if base is None:
                return _Miss.MISSING

            init = _join(base, (_INIT,))

            module, is_complete = self._walk(
                _Module(init if init in self._files else None, (base,)),
                parts,
            )

            return module if is_complete else _Miss.MISSING

        # ``import ollama`` in a file ollama.py means the package.
        if path == _join(folder, (f"{parts[0]}.py",)):
            return self._absolute(folder, parts, without=folder)

        known = self._modules.get((folder, parts))

        if known is None:
            known = self._absolute(folder, parts)
            self._modules[(folder, parts)] = known

        return known

    def _absolute(
        self,
        folder: str,
        parts: tuple[str, ...],
        without: str | None = None,
    ) -> _Module | _Miss:
        first, *rest = parts

        if first in sys.stdlib_module_names or first not in self._holders:
            return _Miss.OUTSIDE

        may_exist = all(name in self._holders for name in rest)
        is_ours = False
        file: str | None = None
        # Folders without __init__.py are one package, wherever they are.
        folders: dict[str, None] = {}

        for group in self._groups(folder, first):
            top = self._child(
                [item for item in group if item != without],
                first,
            )

            if top is None:
                continue

            is_ours = True

            if not may_exist:
                break

            module, is_complete = self._walk(top, rest)

            if is_complete:
                file = module.file
                folders.update(dict.fromkeys(module.folders))

            # A module or a package with an __init__.py ends the search,
            # also where only a part of the name leads to it.
            if module.file is not None or top.file is not None:
                break

        if file is not None or folders:
            return _Module(file, tuple(folders))

        return _Miss.MISSING if is_ours else _Miss.OUTSIDE

    def _walk(
        self,
        module: _Module,
        parts: Iterable[str],
    ) -> tuple[_Module, bool]:
        """The module the parts lead to, and whether all of them did."""

        for name in parts:
            child = self._child(module.folders, name)

            if child is None:
                return module, False

            module = child

        return module, True

    def _child(
        self,
        folders: Iterable[str],
        name: str,
    ) -> _Module | None:
        """Find one module in these folders, in Python's order."""

        holders = self._holders.get(name)

        if holders is None:
            return None

        bare: list[str] = []

        for folder in folders:
            if folder not in holders:
                continue

            inner = _join(folder, (name,))

            if f"{inner}/{_INIT}" in self._files:
                return _Module(f"{inner}/{_INIT}", (inner,))

            if f"{inner}.py" in self._files:
                return _Module(f"{inner}.py", ())

            bare.append(inner)

        return _Module(None, tuple(bare)) if bare else None

    def _groups(
        self,
        folder: str,
        first: str,
    ) -> Iterator[list[str]]:
        """The folders an absolute import is tried from, in order.

        Each group is searched as Python searches its path. The next one
        is tried only if the group does not settle the name, because it
        may not be on the path at all.
        """

        if folder not in self._own_groups:
            self._own_groups[folder] = self._groups_above(folder)

        yield from self._own_groups[folder]

        if first not in self._other_groups:
            # A single file is not enough here: ``import yaml`` must not
            # reach a yaml.py of some other project.
            self._other_groups[first] = [
                (project, group)
                for project in sorted(self._projects)
                if (
                    group := [
                        item
                        for item in (project, _join(project, ("src",)))
                        if _join(item, (first,)) in self._folders
                    ]
                )
            ]

        own = self._own_project(folder)

        for project, group in self._other_groups[first]:
            if project != own:
                yield group

    def _groups_above(
        self,
        folder: str,
    ) -> list[list[str]]:
        """The file's own project, then the repository around it."""

        above = _with_parents(folder)
        project = self._own_project(folder)
        inside: list[str] = []
        around = above

        if project is not None:
            position = above.index(project)
            inside = [
                project,
                _join(project, ("src",)),
                *self._sources(above[:position]),
            ]
            around = above[position + 1 :]

        groups = [inside]

        if around:
            groups.append(["", *self._sources(around[:-1])])

        return [list(dict.fromkeys(group)) for group in groups if group]

    def _own_project(
        self,
        folder: str,
    ) -> str | None:
        """The nearest folder at or above this one with a project file."""

        return next(
            (item for item in _with_parents(folder) if item in self._projects),
            None,
        )

    def _sources(
        self,
        folders: list[str],
    ) -> list[str]:
        """Top down, without packages: Python does not search those."""

        return [
            folder
            for folder in reversed(folders)
            if _join(folder, (_INIT,)) not in self._files
        ]

    def _named(
        self,
        module: _Module,
        name: str,
        steps: int,
        seen: set[tuple[str, str]],
    ) -> _Named:
        """What ``name`` in a module is; ``seen`` ends a circle."""

        file = module.file

        if file is not None and _is_init(file):
            bound = self._bound(file, name, steps, seen)

            if bound:
                return _Named(tuple(bound), file)

        child = self._child(module.folders, name)

        if child is not None:
            return _Named((child,))

        # An ordinary module is not read: it has the name, or passes on
        # a name in a way that is not followed.
        if file is not None and not _is_init(file):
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

        imports = [ref for ref in syntax.imports if _bound_name(ref) == name]

        if imports:
            return [
                value
                for ref in imports
                for value in self._binding(file, ref, steps - 1, seen)
            ] or [file]

        if _defines(syntax, name):
            return [file]

        if name.startswith("_"):
            return []

        return [
            value
            for ref in syntax.imports
            if ref.name == "*"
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

        if isinstance(module, _Miss):
            return ()

        if ref.name is None:
            return (module,)

        named = self._named(module, ref.name, steps, seen)

        if named.values or module.file is None:
            return named.values

        return (module.file,)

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

        if isinstance(module, _Miss) or module.file is None:
            return []

        if _is_init(module.file):
            return self._bound(module.file, name, steps, seen)

        syntax = self._read(module.file)

        if syntax is not None and (
            _defines(syntax, name)
            or any(_bound_name(item) == name for item in syntax.imports)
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


def _module_parts(
    ref: ImportRef,
) -> tuple[str, ...]:
    return tuple(ref.module.split(".")) if ref.module else ()


def _bound_name(
    ref: ImportRef,
) -> str | None:
    """The name an import gives to the file it is in."""

    if ref.name == "*":
        return None

    return ref.alias or ref.name or ref.module.partition(".")[0]


def _defines(
    syntax: FileSyntax,
    name: str,
) -> bool:
    return any(item.qualified_name == name for item in syntax.definitions)


def _as_written(
    ref: ImportRef,
) -> str:
    alias = f" as {ref.alias}" if ref.alias else ""

    if ref.name is None:
        return f"import {ref.module}{alias}"

    return f"from {'.' * ref.level}{ref.module} import {ref.name}{alias}"


def _is_init(
    path: str,
) -> bool:
    return path.rpartition("/")[2] == _INIT


def _join(
    folder: str,
    parts: tuple[str, ...],
) -> str:
    return "/".join((folder, *parts) if folder else parts)


def _parent(
    path: str,
) -> str:
    return path.rpartition("/")[0]


def _with_parents(
    folder: str,
) -> list[str]:
    """The folder and all above it, the repository root last."""

    folders = [folder]

    while folders[-1]:
        folders.append(_parent(folders[-1]))

    return folders


def _parent_above(
    path: str,
    level: int,
) -> str | None:
    """The folder ``level`` dots stand for; None above the repository."""

    folder = _parent(path)

    for _ in range(level - 1):
        if not folder:
            return None

        folder = _parent(folder)

    return folder
