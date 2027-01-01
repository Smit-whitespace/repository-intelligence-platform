"""Files that go on without an import that a change broke.

``try: from app.t import count`` with ``except ImportError`` needs no
work when ``count`` goes. The rule: a file can be left alone only if
every import in it that leads to what is gone, directly or through other
files, is guarded and fails itself. If that can't be told, it is not
left alone. How a line uses a name is not looked at.

An import of a whole module leads to all that its file has, also from
other files, whatever is done with it: ``f = app.front`` can't be
followed. TypeScript has no such guards. Light: the commit hook loads
this file. Chains of files can be long, so nothing here is recursive.

Known limits:

- If several imports of a file in between are broken, the error told of
  may not be the one that Python meets first. That matters only to
  ``except ModuleNotFoundError``.
- ``import app`` leads to a module that ``app/__init__.py`` does not
  import only if the file writes it out: ``app.t``.
- After a guarded import that now fails, a name that nothing else gives
  is missing: using it later raises NameError. That is not listed.
- Nor is a name given in a string beside a guarded import, as in
  ``@patch("app.t.count")``.
"""

from collections.abc import Generator, Iterator

from app.graph.removed import makes
from app.graph.star_groups import Covered, StarGroups
from app.graph.syntax import (
    FileSyntax,
    ImportFailure,
    ImportRef,
    bound_name,
)
from app.graph.versions import Change, Module, StarsNow, Version

__all__ = ["Guards", "Version"]

# A file, or a module without one, and what is asked of it.
_Asked = tuple[str | Module, str]
_Value = tuple[str | Module, tuple[str, ...]]


class Guards:
    """``before`` has the old text of what changed, ``now`` the new one."""

    def __init__(
        self,
        before: Version,
        now: Version,
    ) -> None:
        self._before = before
        self._now = now
        self._searches: dict[str, _Search] = {}
        self._known_leading: dict[
            tuple[str, str],
            dict[str, list[ImportRef]],
        ] = {}
        self._import_failures: dict[
            tuple[str, ImportRef],
            ImportFailure | None,
        ] = {}
        self._failures: dict[_Asked, ImportFailure | None] = {}
        self._change = Change(before, now)
        self._stars = StarsNow(self._change)

    def goes_on_without(
        self,
        path: str,
        target: str,
        name: str | None,
    ) -> bool:
        """Whether a file needs no work after ``target`` lost a name.

        ``name=None`` asks about a target that is gone, as a whole.
        """

        syntax = self._now.read(path)

        if syntax is None or not any(ref.may_fail for ref in syntax.imports):
            return False

        leading = self._leading(syntax, target)
        refs = (
            [ref for found in leading.values() for ref in found]
            if name is None
            else [*leading.get(name, ()), *leading.get(_ALL, ())]
        )

        return bool(refs) and all(
            self._import_failure(path, ref) in ref.may_fail for ref in refs
        )

    def _leading(
        self,
        syntax: FileSyntax,
        target: str,
    ) -> dict[str, list[ImportRef]]:
        """The imports of a file that lead to each name of ``target``."""

        asked = syntax.path, target

        if asked not in self._known_leading:
            if target not in self._searches:
                self._searches[target] = _Search(self._before, target)

            search = self._searches[target]
            uses = _uses(syntax)
            found: dict[str, list[ImportRef]] = {}

            for ref in syntax.imports:
                for name in search.reached(syntax.path, ref, uses):
                    found.setdefault(name, []).append(ref)

            self._known_leading[asked] = found

        return self._known_leading[asked]

    def _import_failure(
        self,
        path: str,
        ref: ImportRef,
    ) -> ImportFailure | None:
        asked = path, ref

        if asked not in self._import_failures:
            self._import_failures[asked] = self._failure(path, ref)

        return self._import_failures[asked]

    def _failure(
        self,
        path: str,
        ref: ImportRef,
    ) -> ImportFailure | None:
        """How an import fails now; None if it works or can't be told."""

        module = Module(path, ref.level, ref.module)

        if self._change.is_gone(module):
            return "file"

        if ref.name is None or ref.name == "*":
            return None

        return self._name_failure(module, ref.name)

    def _name_failure(
        self,
        module: Module,
        name: str,
    ) -> ImportFailure | None:
        """How ``from module import name`` fails, if there is the module.

        Works through ``_steps`` with a stack of its own. A name that
        depends on itself can't be told. What was found out that way is
        kept for this one question only: asked by itself, another name
        of the circle can have an answer.
        """

        in_circle: set[_Asked] = set()
        first = self._asked(module, name)
        open_steps = {first: self._steps(module, name, False)}
        answer: ImportFailure | None = None
        # Of the open ones, those whose answer depends on a circle.
        unsure: set[_Asked] = set()

        if first in self._failures:
            return self._failures[first]

        while True:
            current = next(reversed(open_steps))

            try:
                question = open_steps[current].send(answer)

            except StopIteration as end:
                answer = end.value
                del open_steps[current]

                if answer is not None or current not in unsure:
                    self._failures[current] = answer

                else:
                    in_circle.add(current)

                    if open_steps:
                        unsure.add(next(reversed(open_steps)))

                if not open_steps:
                    return answer

                continue

            asked = self._asked(question[0], question[1])
            answer = None

            if asked in self._failures:
                answer = self._failures[asked]

            elif asked in open_steps or asked in in_circle:
                unsure.add(current)

            else:
                open_steps[asked] = self._steps(*question)

    def _asked(
        self,
        module: Module,
        name: str,
    ) -> _Asked:
        """The same for one file, however it is called."""

        return self._now.file(module) or module, name

    def _steps(
        self,
        module: Module,
        name: str,
        by_star: bool,
    ) -> Generator[
        tuple[Module, str, bool],
        ImportFailure | None,
        ImportFailure | None,
    ]:
        """``_name_failure``; asks for the answers it needs.

        The bool of a question says that an ``import *`` asks it.
        """

        file = self._now.file(module)

        if file is not None:
            syntax = self._now.read(file)

            if syntax is None or syntax.partly_read:
                return None

            # Otherwise the file with the ``import *`` was looked at so.
            if not by_star and self._stars.are_lacking(file, name):
                failure = self._stars.broken(file)

                return failure or self._change.child_failure(module, name)

            refs = [
                (ref, Module(file, ref.level, ref.module))
                for ref in syntax.lookup.top_imports.giving(name)
            ]

            for ref, source in refs:
                failure = None

                if self._change.is_gone(source):
                    failure = "file"

                elif ref.name is not None and ref.name != "*":
                    failure = yield source, ref.name, False

                # Then the file itself can't be imported.
                if failure is not None and failure not in ref.may_fail:
                    return failure

            if makes(syntax, name) or name in syntax.lookup.top_imports.named:
                return None

            for _, source in refs:
                if self._now.file(source) is None:
                    # Of an installed package, nobody can tell.
                    if self._before.file(source) is None:
                        return None

                elif (yield source, name, True) is None:
                    return None

        return self._change.child_failure(module, name)


# Stands for a file as a whole, among its names.
_ALL = "*"


class _Search:
    """Which names of one file imports lead to."""

    def __init__(
        self,
        version: Version,
        target: str,
    ) -> None:
        self._version = version
        self._target = target
        # What does not lead there, for all questions that follow.
        self._others: set[_Value] = set()
        self._starred = StarGroups(self._star_sources, self._names_in)

    def reached(
        self,
        path: str,
        ref: ImportRef,
        uses: dict[str, set[tuple[str, ...]]],
    ) -> set[str]:
        """The names, or only ``_ALL`` if it leads to the whole file."""

        seen: set[_Value] = set()
        names: set[str] = set()
        covered = Covered(self._starred)
        waiting = [
            value
            for use in sorted({(), *uses.get(bound_name(ref) or "", ())})
            for value in _values(path, ref, use)
        ]

        while waiting:
            module, attributes = waiting.pop()
            file = self._version.file(module)
            value = (file or module, attributes)

            if value in seen or value in self._others:
                continue

            seen.add(value)

            if file == self._target:
                if not attributes:
                    return {_ALL}

                names.add(attributes[0])

            if not attributes:
                waiting.extend(self._parts(file))

            elif file is None:
                waiting.append((module.child(attributes[0]), attributes[1:]))

            elif covered.add(file, attributes):
                if self._target in (self._starred.of(file) or ()):
                    names.add(attributes[0])

                waiting.extend(self._sources(module, file, attributes))

        if not names:
            self._others |= seen

        return names

    def _parts(
        self,
        file: str | None,
    ) -> Iterator[tuple[Module, tuple[str, ...]]]:
        """Everything that a file has from elsewhere."""

        if file is not None:
            for ref in self._version.imports(file).all:
                yield from _values(file, ref, ())

    def _sources(
        self,
        module: Module,
        file: str,
        attributes: tuple[str, ...],
    ) -> Iterator[tuple[Module, tuple[str, ...]]]:
        """Where ``.a.b`` of a file may come from, also by ``import *``."""

        name = attributes[0]
        rest = attributes[1:]
        group = self._starred.of(file) or {}

        for member in self._starred.holders(file, name):
            if isinstance(member, str):
                for ref in self._version.imports(member).named.get(name, ()):
                    yield from _values(member, ref, rest)

            if name in self._version.child_names(member):
                # By the name that it was imported by.
                yield (group.get(member) or module).child(name), rest

    def _star_sources(
        self,
        path: str,
    ) -> dict[str | Module, Module | None]:
        """A file and all that an ``import *`` leads to from there.

        Each with the module that one of them says; None for the first.
        """

        found: dict[str | Module, Module | None] = {}
        waiting: list[tuple[str | Module, Module | None]] = [(path, None)]

        while waiting:
            member, module = waiting.pop()

            if member in found:
                continue

            found[member] = module

            if isinstance(member, str):
                for ref in self._version.imports(member).stars:
                    module = Module(member, ref.level, ref.module)
                    waiting.append(
                        (self._version.file(module) or module, module),
                    )

        return found

    def _names_in(
        self,
        member: str | Module,
    ) -> list[str]:
        return [
            *self._version.child_names(member),
            *(
                self._version.imports(member).named
                if isinstance(member, str)
                else ()
            ),
        ]


def _uses(
    syntax: FileSyntax,
) -> dict[str, set[tuple[str, ...]]]:
    """``app.front.count``, by its first name and without it."""

    found: dict[str, set[tuple[str, ...]]] = {}

    for use, _ in syntax.module_uses:
        first, *rest = use.split(".")
        found.setdefault(first, set()).add(tuple(rest))

    return found


def _values(
    path: str,
    ref: ImportRef,
    rest: tuple[str, ...],
) -> Iterator[tuple[Module, tuple[str, ...]]]:
    """What an import gives, with ``.a.b`` after its name."""

    module = Module(path, ref.level, ref.module)

    if ref.name == "*":
        yield module, ()

    elif ref.name is not None:
        yield module, (ref.name, *rest)

    elif ref.alias is not None or "." not in ref.module or not ref.binds:
        yield module, rest

    else:
        # ``import a.b`` loads that file, and gives the name ``a``.
        yield module, ()
        yield Module(path, ref.level, ref.module.partition(".")[0]), rest

