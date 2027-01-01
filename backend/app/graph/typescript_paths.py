"""Follow a TypeScript or JavaScript import to a file of the project.

Only the list of the project's paths, its aliases and the text of files
that may pass a name on are used. Light: the commit hook loads this file,
and it never loads the parser.

Known limits:

- A name that an ordinary file imports and then exports is not followed
  beyond that file. In an ``index`` file it is.
- ``main`` and ``types`` in the package.json of a folder are not read.
- An import that starts with ``/`` is listed as not followed: which
  folder it starts from depends on the server.
- ``import * as ns`` or ``require()`` of an ``index`` file gives an edge
  to that file only, also for the names used of it.
"""

from collections.abc import Callable, Collection, Iterator
from dataclasses import dataclass
from enum import Enum

from app.core.security.secret_files import is_secret_like_name
from app.graph.aliases import Aliases
from app.graph.edges import ImportEdge, NotFollowed, Resolved, in_order
from app.graph.syntax import FileSyntax, ImportRef, bound_name
from app.graph.tsconfig import inside, is_relative

_PYTHON = (".py", ".pyi")
# Of the files that TypeScript and JavaScript imports reach.
ENDINGS = (
    ".ts",
    ".tsx",
    ".d.ts",
    ".js",
    ".jsx",
    ".mts",
    ".cts",
    ".mjs",
    ".cjs",
)
_INDEX_NAMES = frozenset(f"index{ending}" for ending in ENDINGS)

# TypeScript names the file it will write: ``./x.js`` means x.ts.
_WRITTEN_FROM = {
    ".js": (".ts", ".tsx", ".d.ts", ".js", ".jsx"),
    ".jsx": (".tsx", ".ts", ".d.ts", ".jsx", ".js"),
    ".mjs": (".mts", ".d.mts", ".mjs"),
    ".cjs": (".cts", ".d.cts", ".cjs"),
}

# Files looked at for one name. A circle ends by itself; this only keeps
# a huge project from taking for ever.
_MAX_STEPS = 10_000


class _Miss(Enum):
    PACKAGE = "not part of the project"
    MISSING = "part of the project, but no such file"
    TOO_FAR = "too many files to look at"


@dataclass(frozen=True)
class _Exports:
    """Where the names that a file offers come from."""

    own: frozenset[str]
    # Exported name -> the module it comes from and its name there, which
    # is None for the whole module.
    passed_on: dict[str, tuple[str, str | None]]
    # The files of ``export * from``.
    stars: tuple[str, ...]
    # Whether there is an ``export * from`` a file that is missing.
    has_lost_star: bool


class TypeScriptImports:
    def __init__(
        self,
        paths: Collection[str],
        read: Callable[[str], FileSyntax | None],
        aliases: Aliases,
    ) -> None:
        self._files = frozenset(
            path for path in paths if not path.endswith(_PYTHON)
        )
        self._read = read
        self._aliases = aliases

        self._exports: dict[str, _Exports | None] = {}
        self._origins: dict[tuple[str, str], tuple[str | _Miss, ...]] = {}

    def resolve(
        self,
        syntax: FileSyntax,
    ) -> Resolved:
        path = syntax.path
        edges: set[ImportEdge] = set()
        # One entry for each statement, however many names it imports.
        not_followed: dict[tuple[str, int], NotFollowed] = {}

        for ref in syntax.imports:
            for target in self._imported_files(path, ref):
                if target is _Miss.PACKAGE:
                    continue

                if isinstance(target, _Miss):
                    not_followed.setdefault(
                        (ref.module, ref.end_line),
                        NotFollowed(path, ref.line, f'"{ref.module}"'),
                    )

                elif target != path:
                    edges.add(
                        ImportEdge(path, target, ref.name, ref.line, ref.end_line),
                    )

        return Resolved(
            edges=in_order(edges),
            not_followed=tuple(not_followed.values()),
        )

    def _imported_files(
        self,
        path: str,
        ref: ImportRef,
    ) -> Iterator[str | _Miss]:
        """The imported file, and the one its name comes from."""

        file = self._file(path, ref.module)

        yield file

        if isinstance(file, str) and ref.name is not None and ref.name != "*":
            place = (file, ref.name)

            if place not in self._origins:
                self._origins[place] = self._origin(file, ref.name)

            yield from self._origins[place]

    def _file(
        self,
        importing: str,
        module: str,
    ) -> str | _Miss:
        is_ours = False

        for name in _names(module):
            if is_relative(name):
                place = inside(importing.rpartition("/")[0], name)
                places = [] if place is None else [place]
                is_ours = True

            else:
                places = self._aliases.expand(importing, name)
                is_ours = (
                    is_ours
                    or (name.startswith("/") and not name.startswith("//"))
                    or self._aliases.is_alias(importing, name)
                )

            for place in places:
                file = self._at(place)

                if file is not None:
                    return file

        return _Miss.MISSING if is_ours else _Miss.PACKAGE

    def _at(
        self,
        place: str,
    ) -> str | None:
        """The file a path without its ending means."""

        return next((path for path in _choices(place) if path in self._files), None)

    def _origin(
        self,
        file: str,
        name: str,
    ) -> tuple[str | _Miss, ...]:
        """The file that defines a name, or the last one known to have it.

        A miss comes with it if a missing or unreadable file may have it.
        """

        found = file
        is_lost = False
        passed: set[tuple[str, str]] = set()
        seen: set[tuple[str, str]] = set()
        waiting = [(file, name)]

        while waiting:
            place = waiting.pop()

            if place in passed:
                found = file
                break

            if place in seen:
                continue

            if len(seen) == _MAX_STEPS:
                return (_Miss.TOO_FAR,)

            seen.add(place)
            here, wanted = place
            exports = self._exports_of(here)

            if exports is None:
                # An import names ``found`` itself, so that is an answer.
                is_lost = is_lost or here != found

            elif wanted in exports.own:
                return (here,)

            elif wanted in exports.passed_on:
                module, original = exports.passed_on[wanted]
                target = self._file(here, module)

                if isinstance(target, _Miss):
                    return (here, target)

                if original is None:
                    return (target,)

                # No other ``export *`` matters any more.
                passed.add(place)
                found, is_lost = target, False
                waiting = [(target, original)]

            elif wanted != "default":
                is_lost = is_lost or exports.has_lost_star
                waiting.extend((star, wanted) for star in reversed(exports.stars))

        return (found, _Miss.MISSING) if is_lost else (found,)

    def _exports_of(
        self,
        path: str,
    ) -> _Exports | None:
        """What a file exports; None if it holds no code or can't be read."""

        if path not in self._exports:
            is_code = path.endswith(ENDINGS) and not is_secret_like_name(
                path.rpartition("/")[2],
            )
            syntax = self._read(path) if is_code else None

            self._exports[path] = (
                None if syntax is None else self._exports_in(syntax)
            )

        return self._exports[path]

    def _exports_in(
        self,
        syntax: FileSyntax,
    ) -> _Exports:
        stars: dict[str, None] = {}
        has_lost_star = False
        passed_on: dict[str, tuple[str, str | None]] = {}
        imported: dict[str, tuple[str, str | None]] = {}

        for ref in syntax.imports:
            if ref.name == "*" and ref.alias is None:
                file = self._file(syntax.path, ref.module)

                if isinstance(file, str):
                    stars[file] = None

                elif file is _Miss.MISSING:
                    has_lost_star = True

                continue

            name = bound_name(ref)

            if name is not None:
                (passed_on if ref.is_reexport else imported)[name] = (
                    ref.module,
                    None if ref.name == "*" else ref.name,
                )

        own = dict(syntax.exports)

        if syntax.path.rpartition("/")[2] in _INDEX_NAMES:
            for exported, local in syntax.exports:
                if local in imported:
                    passed_on[exported] = imported[local]
                    own.pop(exported, None)

        return _Exports(frozenset(own), passed_on, tuple(stars), has_lost_star)


def _names(
    module: str,
) -> list[str]:
    """The module as written, then without loaders and query."""

    plain = module.rpartition("!")[2].partition("?")[0]

    return [module] if plain in {module, ""} else [module, plain]


def _choices(
    place: str,
) -> Iterator[str]:
    """The files a path can mean, best first."""

    if place and not place.endswith("/"):
        for ending, sources in _WRITTEN_FROM.items():
            if place.endswith(ending):
                stem = place.removesuffix(ending)

                yield from (f"{stem}{source}" for source in sources)

        yield place
        yield from (f"{place}{ending}" for ending in ENDINGS)

        place += "/"

    yield from (f"{place}index{ending}" for ending in ENDINGS)
