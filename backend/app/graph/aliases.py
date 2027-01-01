"""The import names that a project's TypeScript configuration gives.

``paths`` and ``baseUrl`` of the nearest ``tsconfig.json`` or
``jsconfig.json``, with the files it extends and the projects it
references. Where several projects have an alias, ``files`` and
``include`` say which one is for a file. ``tsconfig.py`` reads the files.
The repository's own packages are told from installed ones by the names in
its package.json files.
No path leads out of the repository.

Light: the commit hook loads this file.

Known limits:

- Which file an import of the repository's own package or of a ``#name``
  means is not worked out, so it is listed as not followed. So is a
  relative import that needs ``rootDirs``.
- A path with a backslash is a problem, though TypeScript accepts it.
- An alias that only a referenced project has is followed, though
  TypeScript would not. Bundlers often know such an alias.
"""

import re
from collections.abc import Callable, Collection, Iterable, Iterator, Mapping
from dataclasses import dataclass

from app.graph.edges import NotFollowed
from app.graph.packages import Packages, load_packages
from app.graph.rules import compiled
from app.graph.tsconfig import (
    CONFIG_DIR,
    ConfigFiles,
    Document,
    Settings,
    anchored,
    inside,
    is_relative,
    join,
)

_CONFIG_NAMES = ("tsconfig.json", "jsconfig.json")
# In the last part of an ``include`` pattern, says that it is no folder.
_NOT_A_FOLDER = re.compile(r"[.*?]")
# In one ``include`` or ``exclude``.
_MAX_PATTERNS = 1_000
# Of one of them. Longer than any path, and quick to compile.
_MAX_PATTERN_LENGTH = 300
# A wildcard in ``include`` does not stand for these.
_INSTALLED = {"node_modules", "bower_components", "jspm_packages"}


class _PathMap:
    """The ``paths`` of one configuration."""

    def __init__(
        self,
        places: Mapping[str, tuple[tuple[str, str], ...]],
    ) -> None:
        """``places`` has the folder and text of each place, by pattern."""

        self._places = places
        self._catch_all = places.get("*", ())
        self.has_catch_all = "*" in places

        # The longest text before the star first.
        self._patterns = sorted(
            (
                (*pattern.split("*"), pattern)
                for pattern in places
                if "*" in pattern and pattern != "*"
            ),
            key=lambda item: -len(item[0]),
        )
        self._known: dict[str, list[str] | None] = {}

    def alias(
        self,
        module: str,
    ) -> list[str] | None:
        """Where an alias leads; None if no pattern but ``*`` matches."""

        if module not in self._known:
            self._known[module] = self._look_up(module)

        return self._known[module]

    def whole_names(self) -> list[str]:
        return [name for name in self._places if "*" not in name]

    def _look_up(
        self,
        module: str,
    ) -> list[str] | None:
        if module in self._places and "*" not in module:
            return _put_in(self._places[module], "")

        for before, after, pattern in self._patterns:
            if (
                len(module) >= len(before) + len(after)
                and module.startswith(before)
                and module.endswith(after)
            ):
                star = module[len(before) : len(module) - len(after)]

                return _put_in(self._places[pattern], star)

        return None

    def any_name(
        self,
        module: str,
    ) -> list[str]:
        """Where the pattern ``*`` leads."""

        return _put_in(self._catch_all, module)


def _put_in(
    places: Iterable[tuple[str, str]],
    star: str,
) -> list[str]:
    paths = (inside(folder, text.replace("*", star)) for folder, text in places)

    return [path for path in paths if path is not None]


class _FilePatterns:
    """An ``include`` or ``exclude``, with patterns from the repository's root."""

    def __init__(
        self,
        patterns: Iterable[str],
    ) -> None:
        self._patterns = tuple(patterns)
        # Made when a file is first asked about, and then kept.
        self._expressions: list[re.Pattern[str]] | None = None

    def match(
        self,
        path: str,
    ) -> bool:
        return next(self._matching(path), None) is not None

    def include(
        self,
        path: str,
    ) -> bool:
        """The same, but wildcards leave out what TypeScript never means."""

        unusual = {
            part
            for part in path.split("/")
            if part in _INSTALLED or part.startswith(".")
        }

        return any(
            unusual.issubset(pattern.split("/")) for pattern in self._matching(path)
        )

    def _matching(
        self,
        path: str,
    ) -> Iterator[str]:
        if self._expressions is None:
            self._expressions = [compiled(pattern) for pattern in self._patterns]

        return (
            pattern
            for pattern, expression in zip(
                self._patterns,
                self._expressions,
                strict=True,
            )
            if expression.fullmatch(path)
        )


@dataclass(frozen=True)
class _Project:
    """One configuration, with what it takes from the files it extends."""

    paths: _PathMap | None
    base: str | None
    # Without either of these, a project is for its whole folder.
    names_files: bool
    files: frozenset[str]
    include: _FilePatterns
    exclude: _FilePatterns
    references: tuple[str, ...]

    def covers(
        self,
        path: str,
    ) -> bool:
        """Whether the configuration is meant for this file."""

        if not self.names_files and self.paths is None and self.base is None:
            # It may only list references, and those are then asked.
            return False

        return path in self.files or (
            self.include.include(path) and not self.exclude.match(path)
        )


@dataclass(frozen=True)
class _Scope:
    """What counts for one importing file."""

    # The project the file is part of, or all if that is not known.
    own: tuple[_Project, ...]
    # Further aliases, from projects the file is not part of.
    others: tuple[_PathMap, ...]


class Aliases:
    """Where the names in imports lead, for every file of a repository."""

    def __init__(
        self,
        projects: Mapping[str, _Project],
        problems: tuple[NotFollowed, ...] = (),
        packages: Packages | None = None,
    ) -> None:
        self.problems = problems

        self._packages = packages or Packages()
        self._projects = projects
        # The projects each nearest configuration leads to, itself first.
        self._groups: dict[str, tuple[_Project, ...]] = {}
        self._scopes: dict[str, _Scope] = {}

    def expand(
        self,
        importing: str,
        module: str,
    ) -> list[str]:
        """The paths ``module`` can mean, best first, endings left out.

        Empty for a relative import. A path ends with ``/`` where only a
        folder can be meant.
        """

        return list(self._find(importing, module)[0])

    def is_alias(
        self,
        importing: str,
        module: str,
    ) -> bool:
        """Whether ``module`` means code of the repository, found or not.

        So does a name that a pattern other than ``*`` is meant for, and
        one of the repository's own packages. Any other name may be an
        installed package.
        """

        return self._find(importing, module)[1]

    def whole_names(
        self,
        target: str,
    ) -> set[str]:
        """The aliases without a star that lead to a file, in any project."""

        stem = target.rpartition(".")[0]
        meant = {target, stem, stem.removesuffix("/index")}

        return {
            name
            for path_map in {item.paths for item in self._projects.values()}
            if path_map is not None
            for name in path_map.whole_names()
            if any(
                path.rstrip("/") in meant for path in path_map.alias(name) or ()
            )
        }

    def _find(
        self,
        importing: str,
        module: str,
    ) -> tuple[list[str], bool]:
        if is_relative(module):
            return [], False

        scope = self._scope(importing)

        for project in scope.own:
            if project.paths is not None:
                found = project.paths.alias(module)

                if found is not None:
                    return found, True

        paths = [path for project in scope.own for path in _bare(project, module)]

        for path_map in scope.others:
            found = path_map.alias(module)

            if found is not None:
                return [*paths, *found], True

        return paths, self._packages.has(importing, module)

    def _scope(
        self,
        importing: str,
    ) -> _Scope:
        scope = self._scopes.get(importing)

        if scope is None:
            group = self._group(importing.rpartition("/")[0])
            own = next((item for item in group if item.covers(importing)), None)

            if own is None:
                scope = _Scope(group, ())

            else:
                # Many projects often extend one file, and share its map.
                maps = dict.fromkeys(item.paths for item in group)
                scope = _Scope(
                    (own,),
                    tuple(item for item in maps if item and item is not own.paths),
                )

            self._scopes[importing] = scope

        return scope

    def _group(
        self,
        folder: str,
    ) -> tuple[_Project, ...]:
        if folder in self._groups:
            return self._groups[folder]

        passed = [folder]
        nearest = _config_in(folder, self._projects)

        while nearest is None and passed[-1]:
            passed.append(passed[-1].rpartition("/")[0])
            nearest = _config_in(passed[-1], self._projects)

        # Grows while it is walked.
        paths = [] if nearest is None else [nearest]
        known = set(paths)

        for path in paths:
            for reference in self._projects[path].references:
                if reference not in known:
                    known.add(reference)
                    paths.append(reference)

        group = tuple(self._projects[path] for path in paths)
        self._groups.update(dict.fromkeys(passed, group))

        return group


def _bare(
    project: _Project,
    module: str,
) -> list[str]:
    """Where a name leads that no alias is meant for."""

    if project.paths is not None and project.paths.has_catch_all:
        return project.paths.any_name(module)

    if project.base is None:
        return []

    return _put_in([(project.base, "*")], module)


def _config_in(
    folder: str,
    paths: Collection[str],
) -> str | None:
    return next(
        (
            path
            for name in _CONFIG_NAMES
            if (path := join(folder, name)) in paths
        ),
        None,
    )


def load_aliases(
    paths: Collection[str],
    read: Callable[[str], str | None],
) -> Aliases:
    """Read every tsconfig.json, jsconfig.json and package.json in ``paths``.

    ``read`` gives a file's text, or None if it cannot be read. It is
    asked once for each file, and only for files in ``paths``.
    """

    files = ConfigFiles(paths, read)
    loader = _Loader(files)
    projects: dict[str, _Project] = {}

    # Grows while it is walked.
    waiting = sorted(
        path for path in paths if path.rpartition("/")[2] in _CONFIG_NAMES
    )

    for path in waiting:
        if path not in projects:
            projects[path] = loader.project(files.document(path))
            waiting.extend(projects[path].references)

    packages = load_packages(paths, files)

    return Aliases(projects, files.problems, packages)


class _Loader:
    """Work out what a configuration means, from the settings in its files."""

    def __init__(
        self,
        files: ConfigFiles,
    ) -> None:
        self._files = files
        self._path_maps: dict[tuple[str | None, ...], _PathMap] = {}

    def project(
        self,
        document: Document,
    ) -> _Project:
        settings = self._files.settings(document)
        folder = document.folder
        base = self._base(settings, folder)

        files = self._listed(settings, "files", folder)
        include = self._listed(settings, "include", folder)
        exclude = self._listed(settings, "exclude", folder)

        if files is None and include is None:
            include = [folder]

        if exclude is None:
            # What TypeScript writes is not its source.
            exclude = [
                place
                for key in ("outDir", "declarationDir")
                if (place := _place(settings.get(key), folder)) is not None
            ]

        return _Project(
            paths=self._path_map(settings, folder, base),
            base=base,
            names_files="files" in settings or "include" in settings,
            files=frozenset(files or ()),
            include=_FilePatterns(
                place
                if _NOT_A_FOLDER.search(place.rpartition("/")[2])
                and place != folder
                else join(place, "**")
                for place in include or ()
            ),
            exclude=_FilePatterns(
                pattern
                for place in exclude
                for pattern in (place, join(place, "**"))
            ),
            references=tuple(self._files.references(document)),
        )

    def _listed(
        self,
        settings: Settings,
        key: str,
        config_dir: str,
    ) -> list[str] | None:
        """The paths in ``files``, ``include`` or ``exclude``."""

        written, document = settings.get(key, (None, None))

        if document is None or not isinstance(written, list):
            return None

        if key != "files" and len(written) > _MAX_PATTERNS:
            self._files.too_many(document, key, _MAX_PATTERNS)
            written = written[:_MAX_PATTERNS]

        if key != "files":
            short = [
                item for item in written if len(str(item)) <= _MAX_PATTERN_LENGTH
            ]

            if len(short) < len(written):
                self._files.too_long(document, key, _MAX_PATTERN_LENGTH)
                written = short

        places = (_place((item, document), config_dir) for item in written)

        return [place for place in places if place is not None]

    def _base(
        self,
        settings: Settings,
        config_dir: str,
    ) -> str | None:
        written, document = settings.get("baseUrl", (None, None))

        if written is None or document is None:
            return None

        if not isinstance(written, str):
            self._files.wrong_form(document, "baseUrl")
            return None

        base = inside(*anchored(written, document.folder, config_dir))

        if base is None:
            self._files.problem(
                document,
                "baseUrl",
                written,
                "is not in the repository",
            )
            return None

        return base.rstrip("/")

    def _path_map(
        self,
        settings: Settings,
        config_dir: str,
        base: str | None,
    ) -> _PathMap | None:
        written, document = settings.get("paths", (None, None))

        if written is None or document is None:
            return None

        if not isinstance(written, dict):
            self._files.wrong_form(document, "paths")
            return None

        folder: str | None = document.folder if base is None else base

        if base is None and settings.get("baseUrl", (None,))[0] is not None:
            # A wrong baseUrl: the names are aliases, but lead nowhere.
            folder = None

        # The projects that extend one file mostly mean the same places.
        key = (
            document.path,
            folder,
            config_dir if CONFIG_DIR in document.text else None,
        )

        if key not in self._path_maps:
            self._path_maps[key] = _PathMap(
                {
                    pattern: tuple(
                        self._places(document, places, folder, config_dir),
                    )
                    for pattern, places in written.items()
                    if self._is_pattern(document, pattern, places)
                },
            )

        return self._path_maps[key]

    def _is_pattern(
        self,
        document: Document,
        pattern: str,
        places: object,
    ) -> bool:
        is_valid = (
            pattern.count("*") <= 1
            and isinstance(places, list)
            and all(
                isinstance(place, str) and place.count("*") <= 1
                for place in places
            )
        )

        if not is_valid:
            self._files.wrong_form(document, "paths")

        return is_valid

    def _places(
        self,
        document: Document,
        places: Iterable[str],
        folder: str | None,
        config_dir: str,
    ) -> Iterator[tuple[str, str]]:
        if folder is None:
            return

        for written in places:
            place = anchored(written, folder, config_dir)

            if inside(*place) is None:
                self._files.problem(
                    document,
                    "paths",
                    written,
                    "is not in the repository",
                )

            else:
                yield place


def _place(
    setting: tuple[object, Document] | None,
    config_dir: str,
) -> str | None:
    """The path a setting names, if it is one in the repository."""

    written, document = setting or (None, None)

    if document is None or not isinstance(written, str):
        return None

    place = inside(*anchored(written, document.folder, config_dir))

    return None if place is None else place.rstrip("/")
