"""A project before and after a change, for ``impact.py``.

Standard library only, apart from the TypeScript parser, which is loaded
when there is such a file to read.
"""

from collections.abc import Collection, Iterable, Mapping
from dataclasses import dataclass, field

from app.graph.aliases import Aliases
from app.graph.python_names import Names
from app.graph.python_terms import ClassFacts, FunctionFacts, PythonFile
from app.graph.resolver import ImportEdge, NotFollowed, Resolver
from app.graph.snapshot import LANGUAGES, Readings, Snapshot, build_snapshot
from app.graph.syntax import FileSyntax, Unreadable
from app.graph.typescript_reader import ParserUnavailable, read_typescript
from app.graph.uses import Use

_TYPESCRIPT = (
    ".d.ts",
    ".ts",
    ".tsx",
    ".js",
    ".jsx",
    ".mts",
    ".cts",
    ".mjs",
    ".cjs",
)
_NO_PARSER = "the TypeScript parser could not be loaded"


@dataclass(frozen=True)
class ChangedFile:
    """A staged file: added, changed, deleted or moved."""

    old_path: str | None
    path: str | None
    added: frozenset[int]
    """Line numbers in the staged version."""


@dataclass(frozen=True)
class Affected:
    """A changed definition and the places to look at."""

    path: str
    name: str
    what: str
    uses: tuple[Use, ...] = ()
    is_removed: bool = False
    through: str | None = None
    called_by: str | None = None


class Project:
    """The staged version, and what the changed files were before."""

    def __init__(
        self,
        head: Mapping[str, str],
        index: Mapping[str, str],
        changed: Iterable[ChangedFile],
        readings: Readings,
        *,
        not_read: Collection[str] = (),
        aliases: Aliases | None = None,
        deadline: float | None = None,
    ) -> None:
        self.index = index
        self.changed = tuple(changed)
        self.aliases = aliases
        self._head = head
        self._readings = readings
        self._deadline = deadline
        # Path -> why its old version could not be read.
        self._unreadable: dict[str, str] = {}
        self._syntax: dict[str, FileSyntax | None] = {}
        self._names: Names | None = None

        self.now = build_snapshot(
            index,
            readings,
            not_read={
                *not_read,
                *(
                    file.path
                    for file in self.changed
                    if file.path is not None
                    and _is_source(file.path)
                    and file.path not in index
                ),
            },
            deadline=deadline,
        )
        self.missing = self.now.missing

    def with_old(
        self,
        texts: Mapping[str, str],
    ) -> Snapshot:
        """The staged version, but with the old text of these files."""

        found = build_snapshot(
            {**self.index, **texts},
            self._readings,
            not_read=self.now.not_read,
            deadline=self._deadline,
        )
        self.missing = max(self.missing, found.missing)

        return found

    def old_text(
        self,
        path: str,
    ) -> str:
        return self._head[path]

    def old_syntax(
        self,
        path: str,
    ) -> FileSyntax | None:
        if path not in self._head:
            return None

        found = self._read(path, self._head[path])

        if isinstance(found, Unreadable):
            self._unreadable[path] = found.reason

            return None

        return found

    def syntax(
        self,
        path: str,
    ) -> FileSyntax | None:
        """The staged version of a file, or None if it wasn't read."""

        known = self.now.syntax(path)

        if known is not None or not path.lower().endswith(_TYPESCRIPT):
            return known

        # Until the snapshot reads TypeScript itself.
        if path not in self._syntax:
            text = self.index.get(path)
            found = None if text is None else self._read(path, text)
            self._syntax[path] = (
                None if isinstance(found, Unreadable) else found
            )

        return self._syntax[path]

    def _read(
        self,
        path: str,
        text: str,
    ) -> FileSyntax | Unreadable | None:
        for language in LANGUAGES:
            if path.lower().endswith(language.suffixes):
                found = self._readings.read(path, text, language)

                return found if isinstance(found, Unreadable) else found.syntax

        if not path.lower().endswith(_TYPESCRIPT):
            return None

        try:
            return read_typescript(path, text)

        except ParserUnavailable:
            return Unreadable(_NO_PARSER)

    def not_read(
        self,
    ) -> tuple[str, ...]:
        """Files without a text, now or before the change."""

        before = {
            file.old_path
            for file in self.changed
            if file.old_path is not None
            and _is_source(file.old_path)
            and file.old_path not in self._head
        }

        return tuple(sorted(before.union(self.now.not_read)))

    def not_followed(
        self,
        known: Collection[tuple[str, int]],
    ) -> tuple[NotFollowed, ...]:
        """All but the imports that are listed as places already."""

        return tuple(
            sorted(
                [
                    *(
                        item
                        for item in self.now.not_followed
                        if (item.path, item.line) not in known
                    ),
                    *(
                        NotFollowed(
                            path,
                            1,
                            f"the version before this change: {reason}",
                        )
                        for path, reason in self._unreadable.items()
                    ),
                ],
                key=lambda item: (item.path, item.line),
            ),
        )

    def is_fixture(
        self,
        path: str,
        name: str,
    ) -> bool:
        """Whether pytest calls this function, and gives its arguments."""

        file = self._python(path)

        if file is None:
            return False

        owner, _, last = name.rpartition(".")
        members = file.names

        if owner:
            facts = _class_in(file, owner)
            members = {} if facts is None else facts.members

        return last in members and any(
            isinstance(value, FunctionFacts) and value.fixture_name is not None
            for value in members[last].values
        )

    def has_plain_constructor(
        self,
        path: str,
        name: str,
        *,
        old: bool = False,
    ) -> bool:
        """Whether a class without ``__init__`` surely takes no arguments."""

        file = self._python(path, old=old)
        facts = None if file is None else _class_in(file, name)

        return (
            facts is not None
            and not facts.bases
            and not facts.has_made_init
            and "__new__" not in facts.members
        )

    def may_inherit(
        self,
        path: str,
        name: str,
    ) -> bool:
        """Whether a class may have members that aren't known here."""

        file = self._python(path)
        facts = None if file is None else _class_in(file, name)

        if facts is None or "__getattr__" in facts.members:
            return True

        if self._names is None:
            files = {
                item: found
                for item in self.index
                if (found := self._python(item)) is not None
            }
            self._names = Names(
                files,
                Resolver(self.now.paths, self.now.syntax),
            )

        try:
            return any(
                not isinstance(item, ClassFacts)
                or "__getattr__" in item.members
                for item in self._names.order(facts)
            )

        except RecursionError:
            return True

    def _python(
        self,
        path: str,
        *,
        old: bool = False,
    ) -> PythonFile | None:
        text = (self._head if old else self.index).get(path)
        # Only what is read already: reading costs time.
        found = None if text is None else self._readings.get(path, text)

        return found if isinstance(found, PythonFile) else None


@dataclass
class Edges:
    """Where the imports of a file lead, worked out when asked."""

    project: Project
    snapshot: Snapshot
    # Files whose old version counts.
    old: Mapping[str, FileSyntax] = field(default_factory=dict)

    def __post_init__(self) -> None:
        self._known: dict[str, tuple[ImportEdge, ...]] = {}
        self._resolver = Resolver(
            self.snapshot.paths,
            self._syntax,
            self.project.aliases,
        )

    def of(
        self,
        path: str,
    ) -> tuple[ImportEdge, ...]:
        if path not in self._known:
            syntax = self._syntax(path)
            self._known[path] = (
                ()
                if syntax is None
                else self._resolver.resolve(syntax).edges
            )

        return self._known[path]

    def _syntax(
        self,
        path: str,
    ) -> FileSyntax | None:
        return self.old.get(path) or self.project.syntax(path)


def module_name(
    path: str,
) -> str:
    """The last part of what an import of this file says."""

    return _module(path).rpartition("/")[2]


def same_module(
    path: str,
    paths: Collection[str],
) -> str | None:
    """The file that imports of ``path`` reach now that it is gone.

    ``a.py`` can become ``a/__init__.py``, and ``a.ts`` ``a.tsx``.
    """

    module = _module(path)
    choices = (
        [f"{module}.py", f"{module}/__init__.py"]
        if path.endswith(".py")
        else [
            f"{module}{middle}{ending}"
            for middle in ("", "/index")
            for ending in _TYPESCRIPT
        ]
    )

    return next((item for item in choices if item in paths), None)


def _module(
    path: str,
) -> str:
    """The path without its ending, and of a package its folder."""

    if path.endswith(".py"):
        return path.removesuffix(".py").removesuffix("/__init__")

    ending = next(
        (item for item in _TYPESCRIPT if path.lower().endswith(item)),
        "",
    )

    return path[: len(path) - len(ending)].removesuffix("/index")


def _is_source(
    path: str,
) -> bool:
    return path.lower().endswith((".py", *_TYPESCRIPT))


def _class_in(
    file: PythonFile,
    name: str,
) -> ClassFacts | None:
    return next(
        (item for item in file.classes if item.qualified_name == name),
        None,
    )
