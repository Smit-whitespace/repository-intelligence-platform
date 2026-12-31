"""Uses of a name that a file lost, where no import says the name.

``from app import tokens`` with ``tokens.count(1)``, and ``count(1)``
after ``from app.tokens import *``. It joins the same readings as
``python_uses`` does, but only of the files that are asked for: a commit
hook has no time to read a whole project. Standard library only.
"""

import builtins
from collections.abc import Callable, Collection, Iterator, Mapping
from dataclasses import dataclass

from app.graph.python_names import Names
from app.graph.python_terms import Member, PythonFile, Term, Unbound
from app.graph.python_values import UNKNOWN, UNSURE, Module
from app.graph.python_star_names import StarNames, following
from app.graph.resolver import Resolver
from app.graph.syntax import FileSyntax


@dataclass(frozen=True)
class LostNames:
    """A file that is still there, without some of its names."""

    at: str
    names: Collection[str]
    # Those of them that it had from another file.
    passed_on: Collection[str]


@dataclass(frozen=True)
class Taken:
    """``from target import name``, with the file it leads to at first."""

    line: int
    name: str
    target: str


class _Files(Mapping[str, PythonFile]):
    """The readings of a project, each asked for when it is needed."""

    def __init__(
        self,
        read: Callable[[str], PythonFile | None],
        first: Collection[str],
    ) -> None:
        self._read = read
        # All that is there for whoever wants to see every file.
        self._first = [path for path in first if read(path) is not None]

    def __getitem__(
        self,
        path: str,
    ) -> PythonFile:
        found = self._read(path)

        if found is None:
            raise KeyError(path)

        return found

    def __iter__(self) -> Iterator[str]:
        return iter(self._first)

    def __len__(self) -> int:
        return len(self._first)


class Version:
    """The Python files of a project at one time.

    ``read`` gives None for a file that is not there or can't be read.
    ``first`` are the files that the questions will be about.
    """

    def __init__(
        self,
        paths: Collection[str],
        read: Callable[[str], PythonFile | None],
        first: Collection[str],
    ) -> None:
        self._files = _Files(read, first)
        self.paths = paths
        self.names = Names(self._files, Resolver(paths, self.syntax))

    def syntax(
        self,
        path: str,
    ) -> FileSyntax | None:
        found = self._files.get(path)

        return None if found is None else found.syntax


class LostUses:
    """Compares what names mean before and after a change."""

    def __init__(
        self,
        before: Version,
        now: Version,
    ) -> None:
        self._before = before.names
        self._now = now.names
        self._star_names = StarNames(
            now.paths,
            now.syntax,
            following(now.paths, now.syntax),
            following(before.paths, before.syntax),
        )

    def of(
        self,
        file: PythonFile,
        lost: LostNames,
        taken: Collection[Taken] = (),
    ) -> set[tuple[int, str]]:
        """The line and the name of each place in ``file`` that fails now.

        ``taken`` are its imports from files that may only pass the name on.
        """

        found = {
            (item.line, item.name)
            for item in taken
            if item.name in lost.names
            and self._was_starred(Unbound(item.target, item.name), lost)
        }

        for site in file.sites:
            for term in _with_owners(site.term):
                if (
                    not isinstance(term, (Member, Unbound))
                    or term.name not in lost.names
                ):
                    continue

                try:
                    if self._is_lost(term, lost):
                        found.add((site.line, term.name))

                except RecursionError:
                    # Too long a chain to follow: nothing is said of it.
                    continue

        return found

    def _is_lost(
        self,
        term: Member | Unbound,
        lost: LostNames,
    ) -> bool:
        if isinstance(term, Member):
            owner = self._before.meaning(term.owner).value

            return (
                isinstance(owner, Module)
                and lost.at
                in {f"{owner.location}.py", f"{owner.location}/__init__.py"}
                and self._now.meaning(term) == UNKNOWN
            )

        # Without the ``import *``, Python takes its own ``max`` again.
        return not hasattr(builtins, term.name) and self._was_starred(
            term,
            lost,
        )

    def _was_starred(
        self,
        term: Unbound,
        lost: LostNames,
    ) -> bool:
        """Whether an ``import *`` brought it from there, and nothing does now."""

        if not self._before.is_starred(term) or self._now.is_starred(term):
            return False

        meaning = self._before.meaning(term)

        return (
            meaning is not UNSURE
            and (
                term.name in lost.passed_on
                or (
                    meaning.target is not None
                    and meaning.target[0] == lost.at
                )
            )
            and not self._star_names.may_have(term.path, term.name)
        )


def _with_owners(
    term: Term,
) -> Iterator[Term]:
    """``a.b.c``, ``a.b`` and ``a``"""

    yield term

    while isinstance(term, Member):
        term = term.owner

        yield term
