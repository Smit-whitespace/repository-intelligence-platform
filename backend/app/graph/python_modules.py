"""Find the file or folder of the project that a Python module is.

Nothing is imported or run: a name is looked up in the list of the
project's paths. ``resolver.py`` follows import statements with it.
Standard library only.
"""

import sys
from collections.abc import Collection, Iterable, Iterator
from dataclasses import dataclass
from enum import Enum

_INIT = "__init__.py"
_PROJECT_FILES = frozenset({"pyproject.toml", "setup.py"})


@dataclass(frozen=True)
class PythonModule:
    """What a dotted name stands for, as Python sees it."""

    # None for folders without __init__.py.
    file: str | None
    # Where its submodules are; empty for an ordinary module.
    folders: tuple[str, ...]


class Miss(Enum):
    OUTSIDE = "not part of the project"
    MISSING = "part of the project, but no such module"


class Modules:
    """Every module of one version of a project."""

    def __init__(
        self,
        paths: Collection[str],
    ) -> None:
        self._files = frozenset(
            path for path in paths if path.endswith(".py")
        )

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
            PythonModule | Miss,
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

    def _module(
        self,
        path: str,
        level: int,
        parts: tuple[str, ...],
    ) -> PythonModule | Miss:
        """Look a module up as the file ``path`` would."""

        folder = _parent(path)

        if level:
            base = _parent_above(path, level)

            if base is None:
                return Miss.MISSING

            init = _join(base, (_INIT,))

            module, is_complete = self._walk(
                PythonModule(init if init in self._files else None, (base,)),
                parts,
            )

            return module if is_complete else Miss.MISSING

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
    ) -> PythonModule | Miss:
        first, *rest = parts

        if first in sys.stdlib_module_names or first not in self._holders:
            return Miss.OUTSIDE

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
            return PythonModule(file, tuple(folders))

        return Miss.MISSING if is_ours else Miss.OUTSIDE

    def _walk(
        self,
        module: PythonModule,
        parts: Iterable[str],
    ) -> tuple[PythonModule, bool]:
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
    ) -> PythonModule | None:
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
                return PythonModule(f"{inner}/{_INIT}", (inner,))

            if f"{inner}.py" in self._files:
                return PythonModule(f"{inner}.py", ())

            bare.append(inner)

        return PythonModule(None, tuple(bare)) if bare else None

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


def is_init(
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
