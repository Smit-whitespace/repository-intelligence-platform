"""Whether a file may have a name after an ``import *`` lost it.

``from app.front import count`` with ``from app.tokens import *`` in
front.py fails without ``count`` in tokens.py, unless front.py gets the
name in another way. When that can't be told, it may have it. Light: the
commit hook loads this file.
"""

from collections.abc import Callable, Collection
from functools import cached_property

from app.graph.module_names import module_name
from app.graph.removed import makes
from app.graph.resolver import Resolver
from app.graph.star_groups import Children, Covered, StarGroups
from app.graph.syntax import FileSyntax, ImportRef, ImportsByName

# The files that an import of a file leads to.
Follow = Callable[[str, ImportRef], Collection[str]]
# A file, and a name in it.
_Asked = tuple[str, str]


def following(
    paths: Collection[str],
    read: Callable[[str], FileSyntax | None],
) -> Follow:
    """Follow the imports of Python files in one version of a project."""

    resolver = Resolver(paths, read)

    def follow(path: str, ref: ImportRef) -> set[str]:
        resolved = resolver.resolve(
            FileSyntax(path, "python", (), (ref,), ()),
        )

        return {edge.target for edge in resolved.edges}

    return follow


class StarNames:
    """``paths``, ``read`` and ``now`` are about the version after a change.

    ``before`` follows imports with the files as they were: an
    ``import *`` that led to a file of the project brings nothing if the
    file is gone. One that never did is of an installed package.
    """

    def __init__(
        self,
        paths: Collection[str],
        read: Callable[[str], FileSyntax | None],
        now: Follow,
        before: Follow,
    ) -> None:
        self._paths = paths
        self._read = read
        self._now = now
        self._before = before
        self._steps: dict[_Asked, list[_Asked] | None] = {}
        self._groups = StarGroups(self._starred, self._names_in)

    @cached_property
    def _children(
        self,
    ) -> Children:
        return Children(self._paths)

    def may_have(
        self,
        path: str,
        name: str,
    ) -> bool:
        seen: set[_Asked] = set()
        covered = Covered(self._groups)
        waiting = [(path, name)]

        while waiting:
            asked = waiting.pop()

            if asked in seen:
                continue

            seen.add(asked)

            if not covered.add(*asked):
                continue

            if asked not in self._steps:
                self._steps[asked] = self._look(*asked)

            others = self._steps[asked]

            if others is None:
                return True

            waiting.extend(others)

        return False

    def _look(
        self,
        path: str,
        name: str,
    ) -> list[_Asked] | None:
        """Who else to ask for the name; None if the file may have it."""

        if path not in self._paths:
            return []

        if self._groups.of(path) is None:
            return None

        # An imported ``__getattr__`` answers for any name but its own.
        if name != "__getattr__" and any(
            "__getattr__" in self._imports(file).named
            for file in self._groups.holders(path, "__getattr__")
        ):
            return None

        others: list[_Asked] = []

        for file in self._groups.holders(path, name):
            syntax = self._read(file)

            if (
                syntax is None
                or makes(syntax, name)
                or name in self._children.of_package(file)
            ):
                return None

            for ref in syntax.lookup.top_imports.named.get(name, ()):
                found = self._given_by(file, ref)

                if found is None:
                    return None

                others.extend(found)

        return others

    def _given_by(
        self,
        path: str,
        ref: ImportRef,
    ) -> list[_Asked] | None:
        """The same for one import that gives the file the name."""

        targets = self._now(path, ref)

        if not targets and not self._before(path, ref):
            # Of an installed package, nobody can tell.
            return None

        if ref.name is None or any(
            module_name(target) == ref.name for target in targets
        ):
            # The module itself.
            return None if targets else []

        return [(target, ref.name) for target in targets]

    def _starred(
        self,
        path: str,
    ) -> dict[str, None] | None:
        """A file and all that an ``import *`` leads to from there.

        None if one of them may have any name.
        """

        found: dict[str, None] = {}
        waiting = [path]

        while waiting:
            file = waiting.pop()

            if file in found or file not in self._paths:
                continue

            found[file] = None
            syntax = self._read(file)

            if (
                syntax is None
                or syntax.partly_read
                or makes(syntax, "__getattr__")
            ):
                return None

            for ref in syntax.lookup.top_imports.stars:
                targets = self._now(file, ref)

                if not targets and not self._before(file, ref):
                    return None

                waiting.extend(targets)

        return found

    def _names_in(
        self,
        path: str,
    ) -> Collection[str]:
        syntax = self._read(path)

        return [
            *self._children.of_package(path),
            *self._imports(path).named,
            *(syntax.lookup.definitions if syntax else ()),
            *(syntax.other_names if syntax else ()),
        ]

    def _imports(
        self,
        path: str,
    ) -> ImportsByName:
        syntax = self._read(path)

        return syntax.lookup.top_imports if syntax else ImportsByName(())
