"""Files that go on without an import that a change broke.

``try: from app.t import count`` with ``except ImportError`` needs no
work when ``count`` goes. The rule: a file can be left alone only if
every import in it that leads to what is gone, directly or through other
files, is guarded and fails itself. If that can't be told, it is not
left alone. How a line uses a name is not looked at.

An import of a whole module leads to all that is in that module's file.
Through it to another file, it leads only as far as the file writes it
out: ``app.front.count``. TypeScript has no such guards. Light: the
commit hook loads this file.

Known limit: if several imports of a file in between are broken, the
error told of may not be the one that Python meets first. That matters
only to ``except ModuleNotFoundError``.
"""

from collections.abc import Callable, Collection, Iterator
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

        search = _Search(self._before, target, name)
        leading = [
            ref for ref in syntax.imports if search.is_led_to(syntax, ref)
        ]

        return bool(leading) and all(
            self._failure(path, ref, set()) in ref.may_fail for ref in leading
        )

    def _failure(
        self,
        path: str,
        ref: ImportRef,
        seen: set[tuple[str, str]],
    ) -> ImportFailure | None:
        """How an import fails now; None if it works or can't be told."""

        module = _Module(path, ref.level, ref.module)
        before = self._before.file(module)

        if (
            before is not None
            and self._now.file(module) is None
            and not self._is_folder(before)
        ):
            return "file"

        if ref.name is None or ref.name == "*":
            return None

        return self._name_failure(module, ref.name, seen)

    def _name_failure(
        self,
        module: _Module,
        name: str,
        seen: set[tuple[str, str]],
    ) -> ImportFailure | None:
        file = self._now.file(module)

        if file is not None:
            syntax = self._now.read(file)

            if syntax is None or syntax.partly_read or (file, name) in seen:
                return None

            seen.add((file, name))
            refs = [
                ref
                for ref in _passed_on(syntax)
                if ref.name == "*" or bound_name(ref) == name
            ]

            for ref in refs:
                failure = self._failure(file, ref, seen)

                # Then the file itself can't be imported.
                if failure is not None and failure not in ref.may_fail:
                    return failure

            if offers(replace(syntax, imports=()), name) or any(
                ref.name != "*" or self._is_from_star(file, ref, name, seen)
                for ref in refs
            ):
                return None

        child = module.child(name)
        before = self._before.file(child)

        if self._now.file(child) is not None or (
            self._is_folder(before) if before is not None else file is None
        ):
            return None

        return "name"

    def _is_from_star(
        self,
        file: str,
        ref: ImportRef,
        name: str,
        seen: set[tuple[str, str]],
    ) -> bool:
        """Whether ``import *`` may bring a name."""

        module = _Module(file, ref.level, ref.module)

        if self._now.file(module) is None:
            # Of an installed package, nobody can tell.
            return self._before.file(module) is None

        return self._name_failure(module, name, seen) is None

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
        self._seen: set[tuple[_Module, tuple[str, ...]]] = set()

    def is_led_to(
        self,
        syntax: FileSyntax,
        ref: ImportRef,
    ) -> bool:
        self._seen.clear()

        if ref.name == "*":
            module = _Module(syntax.path, ref.level, ref.module)

            return any(
                self._module_leads(module, (name,))
                for name in self._star_names(module)
            )

        uses = {
            tuple(rest)
            for use, _ in syntax.module_uses
            for first, *rest in [use.split(".")]
            if first == bound_name(ref)
        }

        return any(
            self._leads(syntax.path, ref, use) for use in sorted({(), *uses})
        )

    def _star_names(
        self,
        module: _Module,
    ) -> set[str]:
        """Names that ``import *`` may bring, as far as they matter."""

        file = self._version.file(module)
        syntax = None if file is None else self._version.read(file)

        return {self._name or ""}.union(
            bound_name(ref)
            for ref in (() if syntax is None else _passed_on(syntax))
            if ref.name != "*"
        )

    def _leads(
        self,
        path: str,
        ref: ImportRef,
        rest: tuple[str, ...],
    ) -> bool:
        """Whether an import does, with ``.a.b`` after its name."""

        module = _Module(path, ref.level, ref.module)

        if ref.name is not None:
            return self._module_leads(module, (ref.name, *rest))

        if ref.alias is not None or "." not in ref.module:
            return self._module_leads(module, rest)

        # ``import a.b`` loads that file, and gives the name ``a``.
        return self._version.file(module) == self._target or (
            self._module_leads(
                _Module(path, ref.level, ref.module.partition(".")[0]),
                rest,
            )
        )

    def _module_leads(
        self,
        module: _Module,
        attributes: tuple[str, ...],
    ) -> bool:
        """Whether a module does, or ``.a.b`` of it."""

        if (module, attributes) in self._seen:
            return False

        self._seen.add((module, attributes))
        file = self._version.file(module)

        if file == self._target and (
            not attributes or self._name in {None, attributes[0]}
        ):
            return True

        if not attributes:
            return False

        if file is not None and self._passes_on(file, attributes):
            return True

        return self._module_leads(module.child(attributes[0]), attributes[1:])

    def _passes_on(
        self,
        file: str,
        attributes: tuple[str, ...],
    ) -> bool:
        """Whether an import gives this file a name that leads on."""

        syntax = self._version.read(file)

        for ref in () if syntax is None else _passed_on(syntax):
            if ref.name == "*":
                module = _Module(file, ref.level, ref.module)

                if self._module_leads(module, attributes):
                    return True

            elif bound_name(ref) == attributes[0] and self._leads(
                file,
                ref,
                attributes[1:],
            ):
                return True

        return False


def _passed_on(
    syntax: FileSyntax,
) -> Iterator[ImportRef]:
    """The imports that give a file its names."""

    return (
        ref for ref in syntax.imports if not is_inside_a_definition(syntax, ref)
    )
