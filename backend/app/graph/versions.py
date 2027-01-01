"""A project before and after a change, for ``guards.py``.

Which modules are gone, and which names no ``import *`` brings any more.
Light: the commit hook loads this file. Nothing here is recursive.
"""

from collections.abc import Callable, Collection, Iterator
from dataclasses import dataclass, replace
from functools import cached_property

from app.graph.module_names import is_folder_left
from app.graph.python_modules import folder_above
from app.graph.removed import makes
from app.graph.resolver import Resolver
from app.graph.star_groups import MAX_KEPT, Children, StarGroups
from app.graph.syntax import (
    FileSyntax,
    ImportFailure,
    ImportRef,
    ImportsByName,
)


@dataclass(frozen=True)
class Module:
    """A module by the name that a file calls it."""

    path: str
    level: int
    name: str

    def child(
        self,
        name: str,
    ) -> "Module":
        return replace(self, name=f"{self.name}.{name}" if self.name else name)


class Version:
    """The files of a project at one time.

    ``read`` gives a file's syntax, or None if it cannot be read. It is
    asked only for files that an import leads to.
    """

    def __init__(
        self,
        paths: Collection[str],
        read: Callable[[str], FileSyntax | None],
    ) -> None:
        self.paths = paths
        self.read = read
        self._resolver = Resolver(paths, read)
        self._files: dict[Module, str | None] = {}

    def imports(
        self,
        path: str,
    ) -> ImportsByName:
        """Those that give a file its names; none if it can't be read."""

        syntax = self.read(path)

        return ImportsByName(()) if syntax is None else syntax.lookup.top_imports

    @cached_property
    def _children(
        self,
    ) -> Children:
        return Children(self.paths)

    def child_names(
        self,
        member: str | Module,
    ) -> Collection[str]:
        """The names of all modules there may be in a file or folder."""

        if isinstance(member, str):
            return self._children.of_package(member)

        name = member.name.rpartition(".")[2]

        if name:
            return self._children.of_any(name)

        folder = folder_above(member.path, member.level)

        return () if folder is None else self._children.in_folder(folder)

    def file(
        self,
        module: Module,
    ) -> str | None:
        """None for a plain folder, and for what is not there."""

        if module not in self._files:
            # Any file of the folder will do, but not the module itself.
            path = (
                f"{module.path.rpartition('/')[0]}/ "
                if module.level
                else module.path
            )
            ref = ImportRef(module.name, module.level, None, None, 1, 1)
            edges = self._resolver.resolve(
                FileSyntax(path, "python", (), (ref,), ()),
            ).edges
            self._files[module] = edges[0].target if edges else None

        return self._files[module]


class Change:
    """What of one version is no longer there in the next."""

    def __init__(
        self,
        before: Version,
        now: Version,
    ) -> None:
        self.before = before
        self.now = now
        self._folders_left: dict[str, bool] = {}

    def is_gone(
        self,
        module: Module,
    ) -> bool:
        return (
            self.before.file(module) is not None
            and self.now.file(module) is None
            and not self._is_folder_now(module)
        )

    def child_failure(
        self,
        module: Module,
        name: str,
    ) -> ImportFailure | None:
        """How importing ``name`` fails if only a file can give it."""

        child = module.child(name)

        if self.now.file(child) is not None or self._is_folder_now(child):
            return None

        if self.before.file(child) is not None:
            return "name"

        is_there = self.now.file(module) is not None

        return "name" if is_there or self._is_folder_now(module) else None

    def _is_folder_now(
        self,
        module: Module,
    ) -> bool:
        """Whether a file that is gone can be imported as a folder."""

        before = self.before.file(module)

        if before is None:
            return False

        if before not in self._folders_left:
            self._folders_left[before] = is_folder_left(
                before,
                self.now.paths,
            )

        return self._folders_left[before]


class StarsNow:
    """The ``import *`` of a file, and what they can't bring any more."""

    def __init__(
        self,
        change: Change,
    ) -> None:
        self._change = change
        self._now = change.now
        self._starred = StarGroups(self._star_sources, self._names_in)
        self._broken: dict[str, ImportFailure | None] = {}

    def are_lacking(
        self,
        file: str,
        name: str,
    ) -> bool:
        """Whether no ``import *`` can bring a name, however far it leads.

        Only a short way to the answer of ``Guards``, which would ask
        each of those files. It is not taken where it gets long itself.
        """

        return (
            bool(self._now.imports(file).stars)
            and self._starred.size < MAX_KEPT
            and self._starred.of(file) is not None
            and not self._starred.holders(file, name)
        )

    def broken(
        self,
        file: str,
    ) -> ImportFailure | None:
        """How the ``import *`` of a file fail, if no guard takes it."""

        if file not in self._broken:
            self._broken[file] = next(
                (
                    "file"
                    for ref in self._now.imports(file).stars
                    if "file" not in ref.may_fail
                    and self._change.is_gone(Module(file, ref.level, ref.module))
                ),
                None,
            )

        return self._broken[file]

    def _star_sources(
        self,
        path: str,
    ) -> dict[str, None] | None:
        """A file and all that an ``import *`` leads to from there.

        None if that leads round in a circle or out of the project, or to
        a file that may have any name. Nobody gets further than a file
        that can't be imported itself.
        """

        found: dict[str, None] = {}
        # The way to the file looked at, each with what is left of it.
        trail: dict[str, Iterator[ImportRef]] = {}
        file: str | None = path

        while True:
            if file is not None:
                syntax = self._now.read(file)

                if (
                    file in trail
                    or syntax is None
                    or syntax.partly_read
                    or makes(syntax, "__getattr__")
                ):
                    return None

                is_end = file in found or self.broken(file) is not None
                stars = syntax.lookup.top_imports.stars
                trail[file] = iter(() if is_end else stars)
                found[file] = None

            if not trail:
                return found

            current = next(reversed(trail))
            ref = next(trail[current], None)
            file = None

            if ref is None:
                del trail[current]

                continue

            source = Module(current, ref.level, ref.module)
            file = self._now.file(source)

            if file is None and self._change.before.file(source) is None:
                return None

    def _names_in(
        self,
        path: str,
    ) -> list[str]:
        syntax = self._now.read(path)

        return [
            *self._now.child_names(path),
            *self._now.imports(path).named,
            *(syntax.lookup.definitions if syntax else ()),
            *(syntax.other_names if syntax else ()),
        ]
