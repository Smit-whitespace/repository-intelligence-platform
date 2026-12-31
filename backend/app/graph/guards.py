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
        self._searches: dict[tuple[str, str | None], _Search] = {}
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

        if (target, name) not in self._searches:
            self._searches[target, name] = _Search(self._before, target, name)

        search = self._searches[target, name]
        leading = [
            ref for ref in syntax.imports if search.is_led_to(syntax, ref)
        ]

        return bool(leading) and all(
            self._failure(path, ref) in ref.may_fail for ref in leading
        )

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
        before = self._before.file(module)

        return (
            before is not None
            and self._now.file(module) is None
            and not self._is_folder(before)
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
                for ref in _passed_on(syntax)
                if ref.name == "*" or bound_name(ref) == name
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

        return self._child_failure(module, name, is_there=file is not None)

    def _child_failure(
        self,
        module: _Module,
        name: str,
        *,
        is_there: bool,
    ) -> ImportFailure | None:
        """How importing ``name`` fails if only a file can give it."""

        child = module.child(name)
        before = self._before.file(child)

        if self._now.file(child) is not None or (
            self._is_folder(before) if before is not None else not is_there
        ):
            return None

        return "name"

    def _is_folder(
        self,
        file: str,
    ) -> bool:
        """Whether a package without its ``__init__.py`` is still there."""

        folder, _, last = file.rpartition("/")

        return last == "__init__.py" and any(
            path.startswith(f"{folder}/") and path.endswith(".py")
            for path in self._now.paths
        )


class _Search:
    """Whether imports lead to one name of a file, or to the file."""

    def __init__(
        self,
        version: Version,
        target: str,
        name: str | None,
    ) -> None:
        self._version = version
        self._target = target
        self._name = name
        # What does not lead there, for all questions that follow.
        self._others: set[_Value] = set()

    def is_led_to(
        self,
        syntax: FileSyntax,
        ref: ImportRef,
    ) -> bool:
        # ``app.front.count``, without the first name.
        uses = {
            tuple(rest)
            for use, _ in syntax.module_uses
            for first, *rest in [use.split(".")]
            if first == bound_name(ref)
        }
        seen: set[_Value] = set()
        waiting = [
            value
            for use in sorted({(), *uses})
            for value in _values(syntax.path, ref, use)
        ]

        while waiting:
            module, attributes = waiting.pop()
            file = self._version.file(module)
            value = (file or module, attributes)

            if value in seen or value in self._others:
                continue

            seen.add(value)

            if file == self._target and (
                not attributes or self._name in {None, attributes[0]}
            ):
                return True

            waiting.extend(self._sources(module, file, attributes))

        self._others |= seen

        return False

    def _sources(
        self,
        module: _Module,
        file: str | None,
        attributes: tuple[str, ...],
    ) -> Iterator[tuple[_Module, tuple[str, ...]]]:
        """Where a module, or ``.a.b`` of it, may come from."""

        syntax = None if file is None else self._version.read(file)

        if file is not None and syntax is not None:
            for ref in _passed_on(syntax):
                if not attributes:
                    # Everything that the module has.
                    yield from _values(file, ref, ())

                elif ref.name == "*":
                    yield _Module(file, ref.level, ref.module), attributes

                elif bound_name(ref) == attributes[0]:
                    yield from _values(file, ref, attributes[1:])

        if attributes:
            yield module.child(attributes[0]), attributes[1:]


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


def _passed_on(
    syntax: FileSyntax,
) -> Iterator[ImportRef]:
    """The imports that give a file its names."""

    return (
        ref for ref in syntax.imports if not is_inside_a_definition(syntax, ref)
    )
