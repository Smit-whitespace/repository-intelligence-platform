"""Whether a file may have a name after an ``import *`` lost it.

``from app.front import count`` with ``from app.tokens import *`` in
front.py fails without ``count`` in tokens.py, unless front.py gets the
name in another way. When that can't be told, it may have it. Light: the
commit hook loads this file.
"""

from collections.abc import Callable, Collection
from dataclasses import replace

from app.graph.module_names import module_name
from app.graph.removed import (
    bound_name,
    is_inside_a_definition,
    offers,
)
from app.graph.resolver import Resolver
from app.graph.syntax import FileSyntax, ImportRef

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

    def may_have(
        self,
        path: str,
        name: str,
    ) -> bool:
        seen: set[_Asked] = set()
        waiting = [(path, name)]

        while waiting:
            asked = waiting.pop()

            if asked in seen:
                continue

            seen.add(asked)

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

        syntax = self._read(path)

        if syntax is None or syntax.partly_read:
            return None

        passing = [
            ref
            for ref in syntax.imports
            if (ref.name == "*" or bound_name(ref) == name)
            and not is_inside_a_definition(syntax, ref)
        ]
        rest = tuple(ref for ref in syntax.imports if ref not in passing)

        if offers(replace(syntax, imports=rest), name) or self._has_submodule(
            path,
            name,
        ):
            return None

        others: list[_Asked] = []

        for ref in passing:
            targets = self._now(path, ref)

            if not targets and not self._before(path, ref):
                # Of an installed package, nobody can tell.
                return None

            if ref.name is None or any(
                module_name(target) == ref.name for target in targets
            ):
                # The module itself.
                if targets:
                    return None

                continue

            others.extend(
                (target, name if ref.name == "*" else ref.name)
                for target in targets
            )

        return others

    def _has_submodule(
        self,
        path: str,
        name: str,
    ) -> bool:
        folder, _, last = path.rpartition("/")

        if last != "__init__.py":
            return False

        inner = f"{folder}/{name}".lstrip("/")

        return f"{inner}.py" in self._paths or any(
            other.startswith(f"{inner}/") for other in self._paths
        )
