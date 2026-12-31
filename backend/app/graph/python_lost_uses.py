"""Uses of a name that a file lost, where no import says the name.

``from app import tokens`` with ``tokens.count(1)``, and ``count(1)``
after ``from app.tokens import *``. It joins the same readings as
``python_uses`` does, but only of the files that are asked for: a commit
hook has no time to read a whole project. Standard library only.
"""

from collections.abc import Callable, Collection, Iterator, Mapping
from dataclasses import dataclass

from app.graph.python_names import Names
from app.graph.python_terms import Member, PythonFile, Term, Unbound
from app.graph.python_values import UNKNOWN, UNSURE, Module
from app.graph.resolver import Resolver


@dataclass(frozen=True)
class LostNames:
    """A file that is still there, without some of its names."""

    at: str
    names: Collection[str]
    # Those of them that it had from another file.
    passed_on: Collection[str]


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
        files = _Files(read, first)

        self.names = Names(
            files,
            Resolver(
                paths,
                lambda path: found.syntax if (found := files.get(path)) else None,
            ),
        )


def lost_uses(
    file: PythonFile,
    lost: LostNames,
    before: Version,
    now: Version,
) -> set[tuple[int, str]]:
    """The line and the name of each place in ``file`` that fails now."""

    found: set[tuple[int, str]] = set()

    for site in file.sites:
        for term in _with_owners(site.term):
            if (
                not isinstance(term, (Member, Unbound))
                or term.name not in lost.names
            ):
                continue

            try:
                if _is_lost(term, lost, before.names, now.names):
                    found.add((site.line, term.name))

            except RecursionError:
                # Too long a chain to follow: nothing is said of it.
                continue

    return found


def _with_owners(
    term: Term,
) -> Iterator[Term]:
    """``a.b.c``, ``a.b`` and ``a``"""

    yield term

    while isinstance(term, Member):
        term = term.owner

        yield term


def _is_lost(
    term: Member | Unbound,
    lost: LostNames,
    before: Names,
    now: Names,
) -> bool:
    if isinstance(term, Member):
        owner = before.meaning(term.owner).value

        return (
            isinstance(owner, Module)
            and lost.at in {f"{owner.location}.py", f"{owner.location}/__init__.py"}
            and now.meaning(term) == UNKNOWN
        )

    # One that an ``import *`` brought, and no other brings now.
    if not before.is_starred(term) or now.is_starred(term):
        return False

    meaning = before.meaning(term)

    return meaning is not UNSURE and (
        term.name in lost.passed_on
        or (meaning.target is not None and meaning.target[0] == lost.at)
    )
