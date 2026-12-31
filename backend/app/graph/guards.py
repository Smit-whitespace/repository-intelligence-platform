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

from collections.abc import Callable, Collection, Generator, Iterator
from dataclasses import dataclass, replace

from app.graph.module_names import is_folder_left
from app.graph.removed import bound_name, is_inside_a_definition, offers
from app.graph.resolver import Resolver
from app.graph.syntax import FileSyntax, ImportFailure, ImportRef


@dataclass(frozen=True)
class _Module:
    """A module by the name that a file calls it."""

    path: str
    level: int
    name: str

    def child(
        self,
        name: str,
    ) -> "_Module":
        return replace(self, name=f"{self.name}.{name}" if self.name else name)


class _PassedOn:
    """The imports that give a file its names, by the name they give."""

    def __init__(
        self,
        syntax: FileSyntax,
    ) -> None:
        self.all = [
            ref
            for ref in syntax.imports
            if not is_inside_a_definition(syntax, ref)
        ]
        # With its number, to keep the order of the file.
        self._by_name: dict[str, list[tuple[int, ImportRef]]] = {}

        for item in enumerate(self.all):
            ref = item[1]
            name = "*" if ref.name == "*" else bound_name(ref)
            self._by_name.setdefault(name, []).append(item)

    def giving(
        self,
        name: str,
    ) -> list[ImportRef]:
        """Those that give this name, or may do so as ``import *``."""

        stars = self._by_name.get("*", [])
        named = self._by_name.get(name, []) if name != "*" else []

        return [
            ref
            for _, ref in sorted([*stars, *named], key=lambda item: item[0])
        ]


# A file, or a module without one, and what is asked of it.
_Asked = tuple[str | _Module, str]
_Value = tuple[str | _Module, tuple[str, ...]]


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
        self._files: dict[_Module, str | None] = {}
        self._passed_on: dict[str, _PassedOn] = {}

    def passed_on(
        self,
        syntax: FileSyntax,
    ) -> "_PassedOn":
        if syntax.path not in self._passed_on:
            self._passed_on[syntax.path] = _PassedOn(syntax)

        return self._passed_on[syntax.path]

    def file(
        self,
        module: _Module,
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

        module = _Module(path, ref.level, ref.module)

        if self._is_gone(module):
            return "file"

        if ref.name is None or ref.name == "*":
            return None

        return self._name_failure(module, ref.name)

    def _is_gone(
        self,
        module: _Module,
    ) -> bool:
        return (
            self._before.file(module) is not None
            and self._now.file(module) is None
            and not self._is_folder_now(module)
        )

    def _name_failure(
        self,
        module: _Module,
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
        open_steps = {first: self._steps(module, name)}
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

            asked = self._asked(*question)
            answer = None

            if asked in self._failures:
                answer = self._failures[asked]

            elif asked in open_steps or asked in in_circle:
                unsure.add(current)

            else:
                open_steps[asked] = self._steps(*question)

    def _asked(
        self,
        module: _Module,
        name: str,
    ) -> _Asked:
        """The same for one file, however it is called."""

        return self._now.file(module) or module, name

    def _steps(
        self,
        module: _Module,
        name: str,
    ) -> Generator[
        tuple[_Module, str],
        ImportFailure | None,
        ImportFailure | None,
    ]:
        """``_name_failure``; asks for the answers it needs."""

        file = self._now.file(module)

        if file is not None:
            syntax = self._now.read(file)

            if syntax is None or syntax.partly_read:
                return None

            refs = [
                (ref, _Module(file, ref.level, ref.module))
                for ref in self._now.passed_on(syntax).giving(name)
            ]

            for ref, source in refs:
                failure: ImportFailure | None = None

                if self._is_gone(source):
                    failure = "file"

                elif ref.name is not None and ref.name != "*":
                    failure = yield source, ref.name

                # Then the file itself can't be imported.
                if failure is not None and failure not in ref.may_fail:
                    return failure

            if offers(replace(syntax, imports=()), name) or any(
                ref.name != "*" for ref, _ in refs
            ):
                return None

            for _, source in refs:
                if self._now.file(source) is None:
                    # Of an installed package, nobody can tell.
                    if self._before.file(source) is None:
                        return None

                elif (yield source, name) is None:
                    return None

        return self._child_failure(module, name)

    def _child_failure(
        self,
        module: _Module,
        name: str,
    ) -> ImportFailure | None:
        """How importing ``name`` fails if only a file can give it."""

        child = module.child(name)

        if self._now.file(child) is not None or self._is_folder_now(child):
            return None

        if self._before.file(child) is not None:
            return "name"

        is_there = self._now.file(module) is not None

        return "name" if is_there or self._is_folder_now(module) else None

    def _is_folder_now(
        self,
        module: _Module,
    ) -> bool:
        """Whether a file that is gone can be imported as a folder."""

        before = self._before.file(module)

        return before is not None and is_folder_left(before, self._now.paths)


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

    def reached(
        self,
        path: str,
        ref: ImportRef,
        uses: dict[str, set[tuple[str, ...]]],
    ) -> set[str]:
        """The names, or only ``_ALL`` if it leads to the whole file."""

        seen: set[_Value] = set()
        names: set[str] = set()
        waiting = [
            value
            for use in sorted({(), *uses.get(bound_name(ref), ())})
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

            waiting.extend(self._sources(module, file, attributes))

        if not names:
            self._others |= seen

        return names

    def _sources(
        self,
        module: _Module,
        file: str | None,
        attributes: tuple[str, ...],
    ) -> Iterator[tuple[_Module, tuple[str, ...]]]:
        """Where a module, or ``.a.b`` of it, may come from."""

        syntax = None if file is None else self._version.read(file)

        if file is not None and syntax is not None:
            passed_on = self._version.passed_on(syntax)

            if not attributes:
                # Everything that the module has.
                for ref in passed_on.all:
                    yield from _values(file, ref, ())

            else:
                for ref in passed_on.giving(attributes[0]):
                    if ref.name == "*":
                        yield _Module(file, ref.level, ref.module), attributes

                    else:
                        yield from _values(file, ref, attributes[1:])

        if attributes:
            yield module.child(attributes[0]), attributes[1:]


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
) -> Iterator[tuple[_Module, tuple[str, ...]]]:
    """What an import gives, with ``.a.b`` after its name."""

    module = _Module(path, ref.level, ref.module)

    if ref.name == "*":
        yield module, ()

    elif ref.name is not None:
        yield module, (ref.name, *rest)

    elif ref.alias is not None or "." not in ref.module:
        yield module, rest

    else:
        # ``import a.b`` loads that file, and gives the name ``a``.
        yield module, ()
        yield _Module(path, ref.level, ref.module.partition(".")[0]), rest

