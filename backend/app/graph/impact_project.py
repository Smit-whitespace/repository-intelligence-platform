"""A project before and after a change, for ``impact.py``.

Standard library only, apart from the TypeScript parser, which is loaded
when there is such a file to read.
"""

import re
from collections.abc import Collection, Iterable, Mapping
from dataclasses import dataclass, field, replace

from app.graph.aliases import load_aliases
from app.graph.impact_python import PythonFacts
from app.graph.impact_typescript import TypeScriptFacts
from app.graph.python_terms import PythonFile
from app.graph.resolver import ImportEdge, NotFollowed, Resolver
from app.graph.snapshot import LANGUAGES, Readings, build_snapshot
from app.graph.syntax import FileSyntax, Unreadable
from app.graph.typescript_paths import ENDINGS
from app.graph.typescript_reader import ParserUnavailable, read_typescript
from app.graph.uses import DefinitionKey, Reading, Use

_NO_PARSER = "the TypeScript parser could not be loaded"
_WORD = re.compile(r"[\w$]+")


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
    # Those that fit as they are. They count only if the change wrote them.
    fitting: frozenset[Use] = frozenset()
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
        deadline: float | None = None,
    ) -> None:
        self.index = index
        self.changed = tuple(changed)
        self._head = head
        self._readings = readings
        self._deadline = deadline
        # Path -> why its old version could not be read.
        self._unreadable: dict[str, str] = {}
        self._syntax: dict[str, FileSyntax | None] = {}
        self._words: dict[str, frozenset[str]] = {}
        # For ``uses_with_old``, by language.
        self._joined: list[dict[str, Reading]] = []

        without_text = {
            *not_read,
            *(
                file.path
                for file in self.changed
                if file.path is not None
                and _is_source(file.path)
                and file.path not in index
            ),
        }
        self.aliases = load_aliases({*index, *without_text}, index.get)
        self.now = build_snapshot(
            index,
            readings,
            not_read=without_text,
            deadline=deadline,
            aliases=self.aliases,
        )
        self.missing = self.now.missing
        self.python = PythonFacts(head, index, readings, self.now)
        staged = {file.path for file in self.changed}
        self.typescript = TypeScriptFacts(
            {
                **{
                    path: text
                    for path, text in index.items()
                    if path not in staged
                },
                **head,
            },
            index,
            readings,
            self.aliases,
        )

    def uses_with_old(
        self,
        old: Mapping[str, str],
        users: Collection[str],
    ) -> dict[DefinitionKey, list[Use]]:
        """What ``users`` use in the staged version, with some old files.

        Much faster than a whole graph: the other files only say where a
        name comes from.
        """

        if not self._joined:
            self._joined = [
                {
                    path: found
                    for path, text in self.index.items()
                    if path.lower().endswith(language.suffixes)
                    and (found := self._readings.get(path, text)) is not None
                    and not isinstance(found, Unreadable)
                }
                for language in LANGUAGES
            ]

        joined = [
            self._with_old(known, language.suffixes, old, users)
            for language, known in zip(LANGUAGES, self._joined, strict=True)
        ]
        syntax = {
            path: item.syntax for files in joined for path, item in files.items()
        }
        resolver = Resolver(
            self.now.paths.union(old),
            syntax.get,
            self.aliases,
        )
        uses: dict[DefinitionKey, list[Use]] = {}
        not_reached: set[str] = set()

        for language, files in zip(LANGUAGES, joined, strict=True):
            result = language.find_uses(files, resolver, self._deadline)
            not_reached |= result.not_reached

            for use in result.uses:
                uses.setdefault(use.target, []).append(use)

        self.missing = max(self.missing, self.now.missing + len(not_reached))

        return uses

    def _with_old(
        self,
        known: Mapping[str, Reading],
        suffixes: tuple[str, ...],
        old: Mapping[str, str],
        users: Collection[str],
    ) -> dict[str, Reading]:
        """The readings of one language for ``uses_with_old``."""

        files = {
            path: found
            if path in users or not isinstance(found, PythonFile)
            else replace(found, sites=())
            for path, found in known.items()
            if path not in old
        }

        for path, text in old.items():
            if path.lower().endswith(suffixes):
                language = next(
                    item for item in LANGUAGES if item.suffixes == suffixes
                )
                found = self._readings.read(path, text, language)

                if not isinstance(found, Unreadable):
                    files[path] = found

        return files

    def words(
        self,
        path: str,
    ) -> frozenset[str]:
        """Every word in a staged file."""

        if path not in self._words:
            self._words[path] = frozenset(
                _WORD.findall(self.index.get(path, "")),
            )

        return self._words[path]

    def users(
        self,
        names: Collection[str],
    ) -> set[str]:
        """The files that may use one of these names.

        Each has to say the name, or one that another file gives it.
        """

        found: set[str] = set()
        words = set(names)
        new = set(names)

        while new:
            found.update(
                path
                for path in self.index
                if path not in found and not new.isdisjoint(self.words(path))
            )
            new = {
                alias
                for path in found
                for alias in _other_names_for(words, self.syntax(path))
            } - words
            words |= new

        return found

    def is_allowed_to_fail(
        self,
        path: str,
        line: int,
    ) -> bool:
        """Whether the code goes on without the import on this line."""

        syntax = self.syntax(path)

        return syntax is not None and any(
            ref.may_fail for ref in syntax.imports if ref.line == line
        )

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

        if known is not None or not path.lower().endswith(ENDINGS):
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

        if not path.lower().endswith(ENDINGS):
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


@dataclass
class Edges:
    """Where the imports of a file lead, worked out when asked."""

    project: Project
    # Files whose old version counts.
    old: Mapping[str, FileSyntax] = field(default_factory=dict)

    def __post_init__(self) -> None:
        self._known: dict[str, tuple[ImportEdge, ...]] = {}
        self._resolver = Resolver(
            self.project.now.paths.union(self.old),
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

    def targets(
        self,
        edge: ImportEdge,
    ) -> set[str]:
        """All files that the import of an edge leads to here."""

        return {
            item.target
            for item in self.of(edge.path)
            if (item.line, item.name) == (edge.line, edge.name)
        }

    def _syntax(
        self,
        path: str,
    ) -> FileSyntax | None:
        return self.old.get(path) or self.project.syntax(path)


def _other_names_for(
    names: Collection[str],
    syntax: FileSyntax | None,
) -> set[str]:
    """What a file calls these names, for others that import from it."""

    if syntax is None:
        return set()

    return {
        ref.alias for ref in syntax.imports if ref.alias and ref.name in names
    } | {exported for exported, local in syntax.exports if local in names}


def module_name(
    path: str,
) -> str:
    """The last part of what an import of this file says."""

    return _module(path).rpartition("/")[2]


def module_word(
    path: str,
) -> str:
    """The longest word of ``module_name``, for a search by words."""

    return max(_WORD.findall(module_name(path)), key=len, default="")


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
            for ending in ENDINGS
        ]
    )

    return next((item for item in choices if item in paths), None)


def _module(
    path: str,
) -> str:
    """The path without its ending, and of a package its folder."""

    if path.endswith(".py"):
        return path.removesuffix(".py").removesuffix("/__init__")

    # The longest: ``.d.ts`` also ends with ``.ts``.
    ending = max(
        (item for item in ENDINGS if path.lower().endswith(item)),
        key=len,
        default="",
    )

    return path[: len(path) - len(ending)].removesuffix("/index")


def _is_source(
    path: str,
) -> bool:
    return path.lower().endswith((".py", *ENDINGS))
