"""The graph of one version of a project: definitions, uses, imports.

Built from a map of path to text, and never changed afterwards. Standard
library only: the commit hook's ``--impact`` loads this file.
"""

import hashlib
import threading
import time
from collections import OrderedDict
from collections.abc import Callable, Collection, Iterable, Mapping
from dataclasses import dataclass, field, replace
from typing import Any

from app.graph.aliases import Aliases, load_aliases
from app.graph.assets import without_assets
from app.graph.overrides import Overrides
from app.graph.python_uses import PYTHON
from app.graph.resolver import ImportEdge, NotFollowed, Resolver
from app.graph.syntax import FileSyntax, Unreadable
from app.graph.typescript_reader import ParserUnavailable
from app.graph.typescript_uses import TYPESCRIPT
from app.graph.uses import (
    DefinitionKey,
    FoundUses,
    Language,
    Reading,
    Use,
    is_test_path,
)

__all__ = [
    "DefinitionKey",
    "Readings",
    "Snapshot",
    "Use",
    "build_snapshot",
    "text_hash",
]

LANGUAGES: tuple[Language[Any], ...] = (PYTHON, TYPESCRIPT)
"""Every language with uses. Uses never cross from one to another."""

_TOO_DEEP = "this file is too deeply nested to read"

# Of the time there is: the rest is for joining the files read.
_SHARE_FOR_READING = 0.7


@dataclass(frozen=True, eq=False)
class Snapshot:
    """What uses what, in the files that were read."""

    paths: frozenset[str]
    """The project's files, those in no language of the graph included."""

    missing: int
    """How many files there was no time for, or more than can be read."""

    not_read: tuple[str, ...]
    """Source files that are too large, or that could not be opened.

    All TypeScript and JavaScript files if their parser is missing.
    """

    not_followed: tuple[NotFollowed, ...]
    """Imports that lead nowhere, and files that are no valid code."""

    partly_read: tuple[str, ...]

    _syntax: Mapping[str, FileSyntax] = field(repr=False)
    _uses_of: Mapping[DefinitionKey, tuple[Use, ...]] = field(repr=False)
    _uses_in: Mapping[str, tuple[Use, ...]] = field(repr=False)
    # The two above hold only the uses that name the definition itself.
    _overrides: Overrides = field(repr=False)
    # A file -> the test files that import it.
    _tests: Mapping[str, frozenset[str]] = field(repr=False)
    # Every import that leads to a file of the project.
    _imports: tuple[ImportEdge, ...] = field(repr=False)

    reading: bool = False
    """The files are still being read, so a later graph will have more."""

    outdated: bool = False
    """The files were to be read again, and this graph is from before that."""

    def syntax(
        self,
        path: str,
    ) -> FileSyntax | None:
        return self._syntax.get(path)

    def uses_of(
        self,
        key: DefinitionKey,
    ) -> tuple[Use, ...]:
        """Who uses a definition: ordinary code first, then tests."""

        direct = self._uses_of.get(key, ())
        others = set(self._overrides.uses_of(key, self._uses_of))

        return (
            tuple(sorted({*direct, *others}, key=_tests_last))
            if others
            else direct
        )

    def uses_in(
        self,
        path: str,
    ) -> tuple[Use, ...]:
        """What a file uses, from top to bottom."""

        direct = self._uses_in.get(path, ())
        others = set(self._overrides.uses_by(direct))

        return (
            tuple(sorted({*direct, *others}, key=_position))
            if others
            else direct
        )

    def related(
        self,
        key: DefinitionKey,
    ) -> tuple[DefinitionKey, ...]:
        """The methods this one overrides, and those that override it."""

        return self._overrides.related(key)

    def tests_importing(
        self,
        paths: Collection[str],
    ) -> tuple[str, ...]:
        """The test files that import any of these files themselves."""

        found: set[str] = set()

        for path in paths:
            found |= self._tests.get(path, frozenset())

        return tuple(sorted(found))

    def importers_of(
        self,
        path: str,
    ) -> dict[str, int]:
        """The files that import a file, each with the line of its first import.

        Also an import that uses no definition: for what the file does, or
        for a name that it only passes on.
        """

        found: dict[str, int] = {}

        for edge in self._imports:
            if edge.target == path:
                found[edge.path] = min(edge.line, found.get(edge.path, edge.line))

        return found

    def imported_by(
        self,
        path: str,
    ) -> frozenset[str]:
        """The files of the project that a file imports."""

        return frozenset(
            edge.target for edge in self._imports if edge.path == path
        )


class Readings:
    """What was read of each text, so an unchanged file is read once.

    Kept by path and content, so it can't be out of date. Safe to share
    between threads and projects.
    """

    def __init__(
        self,
        limit: int = 20_000,
    ) -> None:
        self._limit = limit
        self._lock = threading.Lock()
        self._kept: OrderedDict[
            tuple[str, bytes],
            Reading | Unreadable,
        ] = OrderedDict()

    def get(
        self,
        path: str,
        text: str,
    ) -> Reading | Unreadable | None:
        """What is kept of a text, or None; never reads anything."""

        key = (path, text_hash(text))

        with self._lock:
            if key in self._kept:
                self._kept.move_to_end(key)

            return self._kept.get(key)

    def read(
        self,
        path: str,
        text: str,
        language: Language[Any],
    ) -> Reading | Unreadable:
        """Read a file, or give what is kept of it.

        Two threads may read the same new text at once. That does no
        harm, and lets different files be read side by side.
        """

        known = self.get(path, text)

        if known is not None:
            return known

        found: Reading | Unreadable

        try:
            found = language.read(path, text)

        except Unreadable as error:
            found = Unreadable(error.reason)

        except RecursionError:
            found = Unreadable(_TOO_DEEP)

        with self._lock:
            self._kept[path, text_hash(text)] = found

            while len(self._kept) > self._limit:
                self._kept.popitem(last=False)

        return found


def text_hash(
    text: str,
) -> bytes:
    """Equal for equal texts only."""

    # ``surrogatepass``: a text with half a character has a hash too.
    return hashlib.sha256(text.encode("utf-8", "surrogatepass")).digest()


def build_snapshot(
    files: Mapping[str, str],
    readings: Readings,
    *,
    extra_paths: Collection[str] = (),
    not_read: Collection[str] = (),
    deadline: float | None = None,
    aliases: Aliases | None = None,
    on_read: Callable[[], None] | None = None,
) -> Snapshot:
    """Join the texts of a project into its graph.

    ``files`` may hold configuration such as tsconfig.json, which only
    says where imports lead. ``extra_paths`` are files an import may lead
    to although their text is not here, and ``not_read`` those that should
    have had one. ``deadline`` is a ``time.monotonic()``: past it, files
    that are not in ``readings`` yet, and those whose imports or uses were
    not followed, count as missing. ``aliases`` saves reading those of
    ``files`` again. ``on_read`` is called after each file that is read.
    """

    paths = frozenset(files).union(extra_paths, not_read)
    read = _read_all(files, readings, deadline, on_read)
    syntax = {
        path: reading.syntax
        for found in read.by_language
        for path, reading in found.items()
    }
    aliases = aliases or load_aliases(paths, files.get)
    resolver = Resolver(paths, syntax.get, aliases)
    imports = _follow_imports(syntax.values(), resolver, deadline)
    results = [
        language.find_uses(found, resolver, deadline)
        for language, found in zip(LANGUAGES, read.by_language, strict=True)
    ]

    not_reached = imports.not_reached.union(
        *(item.not_reached for item in results),
    )

    partly_read = {path for path, item in syntax.items() if item.partly_read}
    partly_read.update(*(item.partly_read for item in results))

    return Snapshot(
        paths=paths,
        missing=read.missing + len(not_reached),
        not_read=tuple(sorted({*not_read, *read.without_parser})),
        not_followed=_in_order(
            read.unreadable,
            aliases.problems,
            without_assets(imports.not_followed, paths),
        ),
        partly_read=tuple(sorted(partly_read)),
        _syntax=syntax,
        _uses_of=_by_target(results),
        _uses_in=_by_file(results),
        _overrides=Overrides(results),
        _tests=_importing_tests(imports.edges),
        _imports=tuple(imports.edges),
    )


def _in_order(
    *found: Iterable[NotFollowed],
) -> tuple[NotFollowed, ...]:
    return tuple(
        sorted(
            (item for items in found for item in items),
            key=lambda item: (item.path, item.line),
        ),
    )


@dataclass(frozen=True)
class _Followed:
    """Where the imports of all files lead."""

    edges: list[ImportEdge] = field(default_factory=list)
    not_followed: list[NotFollowed] = field(default_factory=list)
    # Files the time ran out for.
    not_reached: set[str] = field(default_factory=set)


def _follow_imports(
    files: Iterable[FileSyntax],
    resolver: Resolver,
    deadline: float | None,
) -> _Followed:
    found = _Followed()

    for item in files:
        if deadline is not None and time.monotonic() > deadline:
            found.not_reached.add(item.path)

            continue

        resolved = resolver.resolve(item)
        found.edges.extend(resolved.edges)
        found.not_followed.extend(resolved.not_followed)

    return found


@dataclass(frozen=True)
class _Read:
    # In the order of LANGUAGES: path -> reading.
    by_language: list[dict[str, Any]]
    unreadable: list[NotFollowed]
    without_parser: list[str]
    missing: int


def _read_all(
    files: Mapping[str, str],
    readings: Readings,
    deadline: float | None,
    on_read: Callable[[], None] | None,
) -> _Read:
    stop = None

    if deadline is not None:
        now = time.monotonic()
        stop = now + max(0.0, deadline - now) * _SHARE_FOR_READING

    result = _Read([{} for _ in LANGUAGES], [], [], 0)
    no_parser: set[tuple[str, ...]] = set()
    missing = 0

    for path in sorted(files):
        for language, found in zip(
            LANGUAGES,
            result.by_language,
            strict=True,
        ):
            if not path.lower().endswith(language.suffixes):
                continue

            # What is kept costs no time, so it is always used.
            reading = readings.get(path, files[path])

            if (
                reading is None
                and language.suffixes not in no_parser
                and (stop is None or time.monotonic() < stop)
            ):
                try:
                    reading = readings.read(path, files[path], language)

                except ParserUnavailable:
                    no_parser.add(language.suffixes)

            if reading is None and language.suffixes in no_parser:
                result.without_parser.append(path)

            elif reading is None:
                missing += 1

            elif isinstance(reading, Unreadable):
                result.unreadable.append(
                    NotFollowed(path, 1, reading.reason),
                )

            else:
                found[path] = reading

        if on_read is not None:
            on_read()

    return replace(result, missing=missing)


def _by_target(
    results: Iterable[FoundUses],
) -> dict[DefinitionKey, tuple[Use, ...]]:
    grouped: dict[DefinitionKey, list[Use]] = {}

    for item in results:
        for use in item.uses:
            grouped.setdefault(use.target, []).append(use)

    return {
        key: tuple(sorted(uses, key=_tests_last))
        for key, uses in grouped.items()
    }


def _by_file(
    results: Iterable[FoundUses],
) -> dict[str, tuple[Use, ...]]:
    grouped: dict[str, list[Use]] = {}

    for item in results:
        for use in item.uses:
            grouped.setdefault(use.path, []).append(use)

    return {
        path: tuple(sorted(uses, key=_position))
        for path, uses in grouped.items()
    }


def _tests_last(
    use: Use,
) -> tuple[bool, tuple[str, int, int, str, DefinitionKey, str]]:
    return is_test_path(use.path), _position(use)


def _position(
    use: Use,
) -> tuple[str, int, int, str, DefinitionKey, str]:
    """Where a use is; the rest only keeps the order always the same."""

    return (
        use.path,
        use.line,
        use.end_line,
        use.kind,
        use.target,
        use.through or "",
    )


def _importing_tests(
    edges: Iterable[ImportEdge],
) -> dict[str, frozenset[str]]:
    grouped: dict[str, set[str]] = {}

    for edge in edges:
        if is_test_path(edge.path):
            grouped.setdefault(edge.target, set()).add(edge.path)

    return {path: frozenset(tests) for path, tests in grouped.items()}
