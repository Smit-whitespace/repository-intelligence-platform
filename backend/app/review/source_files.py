"""The source files of one version of the repository, read from git and parsed.

The checks that look at more than the changed lines share them. The graph code
is imported only when a file has to be parsed: the commit hook loads this module.
"""

from collections.abc import Callable, Collection, Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from app.review.git import StagedPath
from app.review.index_files import (
    BlobReader,
    Contents,
    Version,
    list_index,
    list_tracked,
    read_blobs,
)

if TYPE_CHECKING:
    from app.graph.aliases import Aliases
    from app.graph.edges import NotFollowed
    from app.graph.resolver import Resolved
    from app.graph.syntax import FileSyntax

_TYPESCRIPT = (".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs", ".mts", ".cts")
"""Compared without case, as the reader does."""


@dataclass(frozen=True)
class NoText:
    """Why a file could not be read."""

    reason: str


class SourceFiles:
    """The source files of one version of the repository, read in few git calls.

    ``paths`` holds every tracked name, also of files RIP never reads: a rule
    can be about them, and an import can reach them.
    """

    def __init__(
        self,
        repo: Path,
        version: Version,
        wanted: Collection[str],
        staged: list[StagedPath] | None = None,
        reader: BlobReader | None = None,
        listing: str | None = None,
    ) -> None:
        self._repo = repo
        self._reader = reader
        tracked = list_tracked(repo, version, staged, listing)
        self._blobs = tracked.blobs
        self.paths = tracked.blobs.keys() | tracked.refused.keys()
        self._texts: dict[str, str] = {}
        self._reasons = dict(tracked.refused)
        self._syntax: dict[str, FileSyntax | None] = {}
        self._known_aliases: dict[frozenset[str], Aliases] = {}
        self._asked: set[str] = set()
        self.not_read: list[NotFollowed] = []
        self.partly_read: list[str] = []
        self.alias_problems: tuple[NotFollowed, ...] = ()
        self.lacks_parser = False
        """Whether a TypeScript file was left out because the parser didn't load."""

        self.load(wanted)

    def read(self, path: str) -> str | NoText:
        """The text of a path in ``paths`` that was loaded, or why it has none."""

        text = self._texts.get(path)
        return NoText(self._reasons[path]) if text is None else text

    def text(self, path: str) -> str | None:
        return self._texts.get(path)

    def syntax(self, path: str) -> "FileSyntax | None":
        return self._syntax.get(path)

    def why_unread(self, path: str | None) -> str | None:
        """Why a source file was not read, or not all of it."""

        if path in self.partly_read:
            return "read only in part"

        return next((item.what for item in self.not_read if item.path == path), None)

    def load(self, paths: Collection[str]) -> None:
        wanted = set(paths)

        if any(map(_is_typescript, paths)):
            # Judging them takes the aliases too: one git round for both.
            wanted.update(filter(is_configuration, self._blobs))

        found = read_blobs(
            self._repo,
            {
                path: self._blobs[path]
                for path in wanted
                if path in self._blobs and not self._is_loaded(path)
            },
            self._reader,
        )
        self._texts |= found.texts
        self._reasons |= found.left_out

        if sources := [path for path in paths if is_source(path) and path not in self._syntax]:
            self._parse(sources)

    def named_by(self, blobs: Collection[str]) -> list[str]:
        """The files that may be read and have one of these blob ids."""

        return sorted(path for path, blob in self._blobs.items() if blob in blobs)

    def follow(
        self, paths: Iterable[str], instead: "Mapping[str, FileSyntax] | None" = None
    ) -> "Resolved":
        """The imports of ``paths``, which were loaded before.

        ``instead`` has files to put in the place of others, or beside them, for
        an import to lead to. The resolver asks for a file that may pass a name
        on, such as an ``__init__.py``.
        """

        from app.graph.resolver import Resolved, Resolver

        files = [syntax for path in paths if (syntax := self._syntax.get(path))]
        has_typescript = any(syntax.language == "typescript" for syntax in files)
        others = instead or {}
        all_paths = self.paths | others.keys()
        aliases = self._aliases(all_paths) if has_typescript else None

        def resolve(read: "Callable[[str], FileSyntax | None]") -> "list[Resolved]":
            resolver = Resolver(
                all_paths, lambda path: others.get(path) or read(path), aliases
            )
            return [resolver.resolve(syntax) for syntax in files]

        found = self.settled(resolve)

        return Resolved(
            tuple(edge for item in found for edge in item.edges),
            tuple(miss for item in found for miss in item.not_followed),
        )

    def settled[T](self, work: "Callable[[Callable[[str], FileSyntax | None]], T]") -> T:
        """The answer of ``work``, which is given a function that reads a file.

        All the files it asks for are read together and it starts again, until it
        asks for no new one: one git call for each would slow the hook down.
        """

        while True:
            answer = work(self._known)

            if not self._asked:
                return answer

            self._load_asked()

    def _aliases(self, paths: Collection[str]) -> "Aliases":
        """The import names of the TypeScript configuration in this version.

        A configuration can extend a file of any name, so this starts again
        too. What an unfinished round calls a problem may be a file not loaded yet.
        """

        from app.graph.aliases import load_aliases

        key = frozenset(paths)

        while key not in self._known_aliases:
            aliases = load_aliases(paths, self._known_text)

            if self._asked:
                self._load_asked()
            else:
                self.alias_problems = aliases.problems
                self._known_aliases[key] = aliases

        return self._known_aliases[key]

    def alias_names(self, path: str) -> set[str]:
        """The names that the TypeScript configuration gives to this very file."""

        return self._aliases(self.paths | {path}).whole_names(path)

    def _load_asked(self) -> None:
        asked, self._asked = self._asked, set()
        self.load(asked)

    def _is_loaded(self, path: str) -> bool:
        return path in self._texts or path in self._reasons

    def _known_text(self, path: str) -> str | None:
        if path in self.paths and not self._is_loaded(path):
            self._asked.add(path)

        return self._texts.get(path)

    def _known(self, path: str) -> "FileSyntax | None":
        if path not in self._syntax:
            self._asked.add(path)

        return self._syntax.get(path)

    def _parse(self, paths: Iterable[str]) -> None:
        from app.graph.edges import NotFollowed
        from app.graph.syntax import Unreadable

        for path in paths:
            self._syntax[path] = None

            # In a merge conflict, a staged path may be missing from HEAD.
            if path not in self.paths:
                continue

            text = self.read(path)

            try:
                if isinstance(text, NoText):
                    raise Unreadable(text.reason)
                syntax = _syntax(path, text)
            except Unreadable as error:
                self.not_read.append(NotFollowed(path, 0, error.reason))
                continue

            self._syntax[path] = syntax

            if syntax is None:
                self.lacks_parser = True
            elif syntax.partly_read:
                self.partly_read.append(path)


class Sources:
    """Both versions of the repository, for the checks of one review.

    Each is listed when it is first asked for, and what one check has read or
    parsed, the next one need not. Use it in a ``with`` statement to end the git
    process that reads the files.
    """

    def __init__(self, repo: Path, staged: list[StagedPath]) -> None:
        self._repo = repo
        self._staged = staged
        self._reader: BlobReader | None = None
        self._versions: dict[Version, SourceFiles] = {}
        self._listing: str | None = None

    def __enter__(self) -> "Sources":
        self._reader = BlobReader(self._repo)
        return self

    def __exit__(self, *_: object) -> None:
        if self._reader is not None:
            self._reader.close()

    def listing(self) -> str:
        """What ``list_index`` returns, asked for once."""

        if self._listing is None:
            self._listing = list_index(self._repo)

        return self._listing

    def staged_texts(self, is_wanted: Callable[[str], bool]) -> Contents:
        """The staged files that RIP may read and whose path is wanted.

        Only their entries of the listing are looked at, which may be a long one.
        """

        entries = self.listing().split("\0")
        listing = "\0".join(item for item in entries if is_wanted(item.partition("\t")[2]))
        tracked = list_tracked(self._repo, "index", self._staged, listing)

        return read_blobs(self._repo, tracked.blobs, self._reader)

    def version(self, version: Version, wanted: Collection[str]) -> SourceFiles:
        """One version, with the files in ``wanted`` read."""

        if version in self._versions:
            self._versions[version].load(wanted)
        else:
            self._versions[version] = SourceFiles(
                self._repo,
                version,
                wanted,
                self._staged,
                self._reader,
                self.listing() if version == "index" else None,
            )

        return self._versions[version]


def is_source(path: str) -> bool:
    """Whether RIP reads the imports and definitions of this file."""

    return path.lower().endswith((".py", *_TYPESCRIPT))


def _is_typescript(path: str) -> bool:
    return path.lower().endswith(_TYPESCRIPT)


def is_configuration(path: str) -> bool:
    """Whether the TypeScript aliases may come from this file.

    One that a configuration extends can have any other name.
    """

    if not path.endswith(".json") or "/node_modules/" in f"/{path}":
        return False

    name = path.rpartition("/")[2]
    return name == "package.json" or name.startswith(("tsconfig", "jsconfig"))


def _syntax(path: str, text: str) -> "FileSyntax | None":
    """Read one source file; None if the parser for it could not load."""

    if _is_typescript(path):
        from app.graph.typescript_reader import ParserUnavailable, read_typescript

        try:
            return read_typescript(path, text)
        except ParserUnavailable:
            return None

    from app.graph.python_reader import read_python

    return read_python(path, text)
