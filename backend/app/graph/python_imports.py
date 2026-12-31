"""Follow a Python name through imports to the file that defines it.

``Imports`` is the lowest layer of ``python_names.Names``. Standard
library only.
"""

from collections.abc import Callable, Mapping, Sequence

from app.graph.python_terms import (
    ClassFacts,
    FunctionFacts,
    Imported,
    Nothing,
    PythonFile,
    Term,
    Unbound,
    Variable,
)
from app.graph.python_values import (
    CIRCULAR,
    NONE,
    UNKNOWN,
    UNSURE,
    ClassObject,
    Function,
    Meaning,
    Module,
)
from app.graph.resolver import Resolver
from app.graph.syntax import FileSyntax, ImportRef


class Imports:
    """The names that files give each other."""

    def __init__(
        self,
        files: Mapping[str, PythonFile],
        resolver: Resolver,
    ) -> None:
        self._files = files
        self._resolver = resolver
        self._folders = {
            path[:end]
            for path in files
            for end, letter in enumerate(path)
            if letter == "/"
        }
        self._known: dict[Term, Meaning] = {}
        self._reached: dict[tuple[str, ImportRef], list[str]] = {}
        self._starred: dict[tuple[str, str], Meaning | None] = {}
        # What works out each kind of term; the layers above add theirs.
        self._readers: dict[type, Callable[..., Meaning]] = {
            Unbound: self._unbound,
            Imported: self._imported,
            Nothing: lambda term: Meaning(NONE),
            FunctionFacts: lambda term: Meaning(
                Function(term),
                (term.path, term.qualified_name),
            ),
            ClassFacts: lambda term: Meaning(
                ClassObject(term),
                (term.path, term.qualified_name),
            ),
        }

    def meaning(
        self,
        term: Term | None,
    ) -> Meaning:
        if term is None:
            return UNKNOWN

        known = self._known.get(term)

        if known is not None:
            return known

        self._known[term] = CIRCULAR
        found = CIRCULAR

        try:
            found = self._readers[type(term)](term)

        finally:
            # Also after a RecursionError: work it out again next time.
            if found is CIRCULAR:
                del self._known[term]

            else:
                self._known[term] = found

        return found

    @staticmethod
    def _own(
        meaning: Meaning,
    ) -> Meaning:
        return UNKNOWN if meaning is CIRCULAR else meaning

    def _unbound(
        self,
        term: Unbound,
    ) -> Meaning:
        return self._from_star(term.path, term.name) or UNKNOWN

    def is_starred(
        self,
        term: Unbound,
    ) -> bool:
        """Whether an ``import *`` brings this name, or may bring it."""

        return self._from_star(term.path, term.name) is not None

    def _imported(
        self,
        term: Imported,
    ) -> Meaning:
        ref = term.ref
        targets = self._targets(term.path, ref)

        if ref.name is None:
            if len(targets) != 1:
                return UNKNOWN

            location = _location(targets[0])

            if ref.alias is None:
                # ``import a.b`` binds ``a``.
                for _ in range(ref.module.count(".")):
                    location = location.rpartition("/")[0]

            return Meaning(Module(location))

        found = {
            meaning
            for meaning in (
                self._from_target(term.path, ref, ref.name, target)
                for target in targets
            )
            if meaning is not None
        }

        return found.pop() if len(found) == 1 else UNKNOWN

    def _targets(
        self,
        path: str,
        ref: ImportRef,
    ) -> list[str]:
        """The files that one import reaches."""

        known = self._reached.get((path, ref))

        if known is None:
            resolved = self._resolver.resolve(
                FileSyntax(path, "python", (), (ref,), ()),
            )
            known = sorted({edge.target for edge in resolved.edges})
            self._reached[path, ref] = known

        return known

    def _from_target(
        self,
        path: str,
        ref: ImportRef,
        name: str,
        target: str,
    ) -> Meaning | None:
        location = _location(target)

        if not _is_submodule(path, ref, name, location):
            return self._look_up(target, name)

        # A package may give the name of a submodule to something in it.
        package = f"{location.rpartition('/')[0]}/__init__.py".lstrip("/")

        if package != path:
            meaning = self._look_up(package, name)

            if meaning is not None and meaning != UNKNOWN:
                return meaning

        return Meaning(Module(location))

    def _look_up(
        self,
        path: str,
        name: str,
    ) -> Meaning | None:
        """A name at the top of a file; None if the file has no such name."""

        file = self._files.get(path)

        if file is None:
            return None

        variable = file.names.get(name)

        if variable is not None:
            return self._own(self.meaning(variable))

        return self._from_star(path, name)

    def _from_star(
        self,
        path: str,
        name: str,
    ) -> Meaning | None:
        """A name that ``from x import *`` brought; UNSURE if it may have."""

        file = self._files.get(path)

        if file is None or not file.star_imports:
            return None

        if (path, name) not in self._starred:
            self._starred[path, name] = self._search_stars(path, name)

        return self._starred[path, name]

    def _search_stars(
        self,
        path: str,
        name: str,
    ) -> Meaning | None:
        """The last ``import *`` that brings a name wins.

        One that only may bring it hides what the earlier ones bring.
        """

        for ref in reversed(self._files[path].star_imports):
            # Each file once: they may import each other.
            seen = {path}
            waiting = [(item, True) for item in self._targets(path, ref)]
            found: set[Meaning] = set()

            while waiting:
                target, is_sure = waiting.pop()
                file = self._files.get(target)

                if target in seen or file is None:
                    continue

                seen.add(target)
                gives = _gives(file, name)

                if gives is False:
                    continue

                is_sure = is_sure and gives is True
                variable = file.names.get(name)

                if variable is not None:
                    if not is_sure:
                        return UNSURE

                    found.add(self._own(self.meaning(variable)))

                    continue

                for inner in file.star_imports:
                    waiting.extend(
                        (item, is_sure)
                        for item in self._targets(target, inner)
                    )

            if found:
                return found.pop() if len(found) == 1 else UNKNOWN

        return None

    def _star_may_replace(
        self,
        term: Variable,
        values: Sequence[Term | None],
    ) -> bool:
        """Whether an ``import *`` may have put something else here."""

        path, name = term.key or ("", "")
        file = self._files.get(path)

        # Only names at the top of a file, which have no dot.
        if file is None or not file.star_imports or "." in name:
            return False

        starred = self._from_star(path, name)

        # The definition in the file itself is the better guess.
        if starred is None or starred is UNSURE:
            return False

        last = file.star_imports[-1].line

        for value in values:
            if isinstance(value, (FunctionFacts, ClassFacts)):
                line = value.line

            elif isinstance(value, Imported):
                line = value.ref.line

            else:
                return True

            if line < last and self.meaning(value).target != starred.target:
                return True

        return False

    def _module_member(
        self,
        location: str,
        name: str,
    ) -> Meaning:
        for path in (f"{location}/__init__.py", f"{location}.py"):
            meaning = self._look_up(path, name)

            if meaning is not None:
                return meaning

        inner = f"{location}/{name}"

        if f"{inner}.py" in self._files or inner in self._folders:
            return Meaning(Module(inner))

        return UNKNOWN


def _gives(
    file: PythonFile,
    name: str,
) -> bool | None:
    """Whether ``from file import *`` brings this name, if it is there.

    None if the text does not show it.
    """

    if file.exported is None:
        return not name.startswith("_")

    if name in file.exported.names:
        return True

    return False if file.exported.is_complete else None


def _location(
    path: str,
) -> str:
    return path.removesuffix(".py").removesuffix("/__init__")


def _is_submodule(
    path: str,
    ref: ImportRef,
    name: str,
    location: str,
) -> bool:
    """Whether ``from a import name`` reached the file a/name.py itself."""

    parts = [*(ref.module.split(".") if ref.module else ()), name]

    if ref.level:
        return location.split("/") == [
            *path.split("/")[: -ref.level],
            *parts,
        ]

    return location.split("/")[-len(parts) :] == parts
