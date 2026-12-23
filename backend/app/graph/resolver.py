"""Follow an import to a file of the project.

Nothing is imported or run: a name is looked up in the list of the
project's paths. Standard library only: the commit hook loads this file.
"""

import sys
from collections.abc import Callable, Collection, Iterable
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
        return self._python.resolve(
            syntax,
        )


@dataclass(frozen=True)
class _Hit:
    """The file a dotted name reaches, and the next name in it, if any."""

    file: str
    name: str | None


class _Miss(Enum):
    OUTSIDE = "not part of the project"
    MISSING = "part of the project, but no such file"
    NO_TARGET = "a folder without __init__.py, or the importing file itself"


@dataclass(frozen=True)
class _DottedName:
    """What to look up: at least the first ``shortest`` parts are a file."""

    level: int
    parts: tuple[str, ...]
    shortest: int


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
        # First name of a module -> the folders that hold it. Most names
        # are in none, so an installed package costs one lookup.
        self._holders: dict[str, set[str]] = {}

        for path in self._files:
            self._add(path)

        self._projects = sorted(
            {
                _parent(path)
                for path in paths
                if path.rpartition("/")[2] in _PROJECT_FILES
            },
        )
        self._search_folders: dict[str, tuple[str, ...]] = {}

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
            found = self._find(path, _imported(ref))

            if isinstance(found, _Hit):
                edges.update(
                    ImportEdge(path, target, ref.name, ref.line, ref.end_line)
                    for target in self._targets(found)
                )

            elif found is _Miss.MISSING:
                not_followed[
                    NotFollowed(path, ref.line, _as_written(ref))
                ] = None

        # A use such as ``models.X`` says nothing new when an import
        # statement already leads to that file.
        imported = {edge.target for edge in edges}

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

    def _used_modules(
        self,
        syntax: FileSyntax,
    ) -> Iterable[ImportEdge]:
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
                known[use] = set()
                bound, *attributes = use.split(".")

                for ref in imports.get(bound, ()):
                    found = self._find(
                        syntax.path,
                        _used(ref, attributes),
                    )

                    if isinstance(found, _Hit):
                        known[use].update(
                            (target, found.name)
                            for target in self._targets(found)
                        )

            for target, name in known[use]:
                yield ImportEdge(syntax.path, target, name, line, line)

    def _find(
        self,
        path: str,
        wanted: _DottedName,
    ) -> _Hit | _Miss:
        """Look a dotted name up as the file ``path`` would."""

        parts = wanted.parts
        folders: list[str]

        if wanted.level:
            base = _parent_above(path, wanted.level)

            if base is None:
                return _Miss.MISSING

            folders = [base]

        else:
            folders = self._folders_with(path, parts[0])

            if not folders:
                return _Miss.OUTSIDE

        miss = _Miss.MISSING

        for folder in folders:
            for count in range(len(parts), wanted.shortest - 1, -1):
                file = self._module_file(folder, parts[:count])

                if file is None:
                    continue

                if file != path:
                    return _Hit(
                        file,
                        parts[count] if count < len(parts) else None,
                    )

                if not wanted.level:
                    miss = _Miss.NO_TARGET

                break

            if _join(folder, parts) in self._folders:
                miss = _Miss.NO_TARGET

        return miss

    def _module_file(
        self,
        folder: str,
        parts: tuple[str, ...],
    ) -> str | None:
        module = _join(folder, parts)

        # Python prefers the package if both exist.
        for file in (_join(module, (_INIT,)), f"{module}.py"):
            if file in self._files:
                return file

        return None

    def _folders_with(
        self,
        path: str,
        first: str,
    ) -> list[str]:
        """The folders an absolute import of ``first`` is tried from.

        Known limit: a folder without ``__init__.py`` may hold scripts
        or be a package all the same. It is searched, so ``import redis``
        beside a ``redis.py`` there is taken for that file, even if the
        installed package is meant.
        """

        holders = self._holders.get(first)

        if holders is None or first in sys.stdlib_module_names:
            return []

        return [
            folder
            for folder in self._search_folders_of(_parent(path))
            if folder in holders
            # ``import ollama`` in a file ollama.py means the package.
            and _join(folder, (f"{first}.py",)) != path
        ]

    def _search_folders_of(
        self,
        folder: str,
    ) -> tuple[str, ...]:
        known = self._search_folders.get(folder)

        if known is not None:
            return known

        above = [folder]

        while above[-1]:
            above.append(_parent(above[-1]))

        # A package's own folder is not where its imports are looked for.
        sources = [
            item
            for item in reversed(above)
            if _join(item, (_INIT,)) not in self._files
        ]

        # Several projects may hold a package of the same name, so the
        # nearest project above the file comes before the others.
        own = [item for item in above if item in self._projects]
        projects = dict.fromkeys([*own, *self._projects])

        found = tuple(
            dict.fromkeys(
                [
                    *sources,
                    *(
                        source
                        for project in projects
                        for source in (project, _join(project, ("src",)))
                    ),
                ],
            ),
        )
        self._search_folders[folder] = found

        return found

    def _targets(
        self,
        found: _Hit,
    ) -> set[str]:
        """The file found, and the one an __init__.py has the name from."""

        return {
            found.file,
            *self._origins(found, _MAX_STEPS, set()),
        }

    def _origins(
        self,
        found: _Hit,
        steps: int,
        seen: set[_Hit],
    ) -> set[str]:
        """Where a name comes from; empty if the file does not have it."""

        if found in seen:
            return set()

        seen.add(found)

        name = found.name

        if name is None or not _is_init(found.file) or not steps:
            return {found.file}

        syntax = self._read(found.file)

        if syntax is None:
            return set()

        imports = [ref for ref in syntax.imports if _bound_name(ref) == name]

        if imports:
            origins: set[str] = set()

            for ref in imports:
                source = self._find(found.file, _binding(ref))

                if isinstance(source, _Hit):
                    origins |= self._origins(source, steps - 1, seen) or {
                        source.file,
                    }

            return origins or {found.file}

        if _defines(syntax, name):
            return {found.file}

        if name.startswith("_"):
            return set()

        return self._star_origins(syntax, name, steps, seen)

    def _star_origins(
        self,
        syntax: FileSyntax,
        name: str,
        steps: int,
        seen: set[_Hit],
    ) -> set[str]:
        """Where ``from .x import *`` gets a name; only a sure answer."""

        origins: set[str] = set()

        for ref in syntax.imports:
            if ref.name != "*":
                continue

            source = self._find(syntax.path, _imported(ref))

            if not isinstance(source, _Hit):
                continue

            if _is_init(source.file):
                origins |= self._origins(
                    _Hit(source.file, name),
                    steps - 1,
                    seen,
                )

            else:
                module = self._read(source.file)

                if module is not None and (
                    _defines(module, name)
                    or any(_bound_name(item) == name for item in module.imports)
                ):
                    origins.add(source.file)

        return origins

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


def _imported(
    ref: ImportRef,
) -> _DottedName:
    """What an import statement asks for."""

    module = _module_parts(ref)

    if ref.name is None or ref.name == "*":
        return _DottedName(ref.level, module, len(module))

    return _DottedName(ref.level, (*module, ref.name), len(module))


def _binding(
    ref: ImportRef,
) -> _DottedName:
    """What the name an import binds stands for."""

    if ref.name is None and ref.alias is None:
        # ``import a.b`` binds ``a``.
        return _DottedName(0, _module_parts(ref)[:1], 1)

    return _imported(ref)


def _used(
    ref: ImportRef,
    attributes: list[str],
) -> _DottedName:
    """What ``x.y.z`` asks for, when ``ref`` binds ``x``."""

    bound = _binding(ref).parts

    return _DottedName(ref.level, (*bound, *attributes), len(bound))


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
