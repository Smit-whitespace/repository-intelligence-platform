"""Who of many files has a name, for files with many ``import *``.

To ask each of 1,000 files for each of 1,000 names takes too long for a
commit hook. So it is kept which files have a name, and only those are
asked. Light: the commit hook loads this file.
"""

from collections.abc import Callable, Collection, Hashable, Iterable, Mapping
from typing import Any

from app.graph.python_modules import is_init

# Files in all groups together. Past that they are made again when asked
# for, so that a chain of ``import *`` can't fill the memory.
MAX_KEPT = 200_000


class StarGroups[F: Hashable, T]:
    """For a file, those that its ``import *`` lead to, and who has a name.

    ``find`` gives the group of a file, with what the caller wants to know
    of each member, or None if nothing can be said of it. ``names_of``
    gives every name that a member may have, or None if it has to be asked
    for any name.
    """

    def __init__(
        self,
        find: Callable[[str], Mapping[F, T] | None],
        names_of: Callable[[F], Iterable[str] | None],
    ) -> None:
        self._find = find
        self._names_of = names_of
        self._groups: dict[str, Mapping[F, T] | None] = {}
        self._kept = 0
        # Files put in any group so far, each time it was.
        self.size = 0
        # Name -> the members of any group that may have it.
        self._holders: dict[str, set[F]] = {}
        self._noted: set[F] = set()
        self._always: set[F] = set()

    def of(
        self,
        path: str,
    ) -> Mapping[F, T] | None:
        if path not in self._groups:
            group = self._find(path)

            if self._kept > MAX_KEPT:
                self._groups.clear()
                self._kept = 0

            self._groups[path] = group
            self._kept += len(group or ())
            self.size += len(group or ())

            for member in group or ():
                self._note(member)

        return self._groups[path]

    def _note(
        self,
        member: F,
    ) -> None:
        if member in self._noted:
            return

        self._noted.add(member)
        names = self._names_of(member)

        if names is None:
            self._always.add(member)

        for name in names or ():
            self._holders.setdefault(name, set()).add(member)

    def holders(
        self,
        path: str,
        name: str,
    ) -> list[F]:
        """The members of a file's group that may have a name, in no order."""

        group = self.of(path) or {}

        return [
            *_both(self._holders.get(name, ()), group),
            *_both(self._always, group),
        ]


class Covered:
    """Files that need no asking: an ``import *`` led to them already."""

    def __init__(
        self,
        groups: StarGroups[Any, Any],
    ) -> None:
        self._groups = groups
        self._asked: dict[Hashable, list[Collection[Any]]] = {}
        self._size = 0

    def add(
        self,
        path: str,
        name: Hashable,
    ) -> bool:
        """Note that a file is asked for a name; False if it need not be."""

        asked = self._asked.setdefault(name, [])

        if any(path in group for group in asked):
            return False

        group = self._groups.of(path) or ()
        self._size += len(group)

        if len(group) > 1 and self._size < MAX_KEPT:
            asked.append(group)

        return True


def _both[F](
    some: Collection[F],
    others: Collection[F],
) -> list[F]:
    """What is in two sets, in the time that the smaller one takes."""

    if len(some) > len(others):
        some, others = others, some

    return [item for item in some if item in others]


class Children:
    """The names of the modules and folders in each folder of a project."""

    def __init__(
        self,
        paths: Iterable[str],
    ) -> None:
        self._names: dict[str, set[str]] = {}
        # The last part of a folder's path -> the folders called so.
        self._called: dict[str, set[str]] = {}

        for path in paths:
            folder, _, name = path.rpartition("/")

            if name.endswith(".py"):
                self._names.setdefault(folder, set()).add(
                    name.removesuffix(".py"),
                )

            while folder:
                inner = folder
                folder, _, name = inner.rpartition("/")
                names = self._names.setdefault(folder, set())

                if name in names and inner in self._called.get(name, ()):
                    break

                names.add(name)
                self._called.setdefault(name, set()).add(inner)

    def of_package(
        self,
        path: str,
    ) -> Collection[str]:
        """What is beside an ``__init__.py``; an ordinary module has none."""

        if not is_init(path):
            return ()

        return self.in_folder(path.rpartition("/")[0])

    def in_folder(
        self,
        folder: str,
    ) -> Collection[str]:
        return self._names.get(folder, ())

    def of_any(
        self,
        name: str,
    ) -> set[str]:
        """What is in any folder of this name."""

        return {
            child
            for folder in self._called.get(name, ())
            for child in self._names.get(folder, ())
        }
