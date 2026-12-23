"""The import names that a project's TypeScript configuration gives.

``paths`` and ``baseUrl`` of the nearest ``tsconfig.json`` or
``jsconfig.json``, with the files it extends and the projects it
references. Where several projects have an alias, ``files`` and
``include`` say which one is for a file. ``tsconfig.py`` reads the files.
No path leads out of the repository.

Light: the commit hook loads this file.

Known limits:

- ``rootDirs``, ``imports`` in package.json and the packages of a
  workspace are not looked at.
- A path with a backslash is a problem, though TypeScript accepts it.
- An alias that only a referenced project has is followed, though
  TypeScript would not. Bundlers often know such an alias.
"""

import re
from collections.abc import Callable, Collection, Iterable, Iterator, Mapping
from dataclasses import dataclass

from app.graph.edges import NotFollowed
from app.graph.rules import matches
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


@dataclass(frozen=True)
class _Project:
    """One configuration, with what it takes from the files it extends."""

    folder: str
    paths: _PathMap | None
    base: str | None
    # Patterns from the repository's root; None if the setting is absent.
    files: tuple[str, ...] | None
    include: tuple[str, ...] | None
    exclude: tuple[str, ...]
    references: tuple[str, ...]

    def covers(
        self,
        path: str,
    ) -> bool:
        """Whether the configuration is meant for this file."""

        if self.files is None and self.include is None:
            # It is for its whole folder. One without any alias may only
            # list references, and those are then asked.
            return (self.paths is not None or self.base is not None) and (
                path.startswith(f"{self.folder}/" if self.folder else "")
            )

        return path in (self.files or ()) or (
            any(matches(pattern, path) for pattern in self.include or ())
            and not any(matches(pattern, path) for pattern in self.exclude)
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
    ) -> None:
        self.problems = problems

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
        """Whether a pattern other than ``*`` is meant for ``module``.

        Such a name is a file of the project, even if there is none. Any
        other name may be an installed package.
        """

        return self._find(importing, module)[1]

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

        return paths, False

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
    """Read every configuration of the repository that ``paths`` lists.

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

    return Aliases(projects, tuple(files.problems))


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

        return _Project(
            folder=folder,
            paths=self._path_map(settings, folder, base),
            base=base,
            files=_patterns(settings, "files", folder),
            include=_patterns(settings, "include", folder),
            exclude=_patterns(settings, "exclude", folder) or (),
            references=tuple(self._files.references(document)),
        )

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


def _patterns(
    settings: Settings,
    key: str,
    config_dir: str,
) -> tuple[str, ...] | None:
    """``files``, ``include`` or ``exclude``, as ``rules.matches`` takes them."""

    written, document = settings.get(key, (None, None))

    if document is None or not isinstance(written, list):
        return None

    patterns: list[str] = []

    for item in written:
        place = (
            inside(*anchored(item, document.folder, config_dir))
            if isinstance(item, str)
            else None
        )

        if place is None:
            continue

        place = place.rstrip("/")
        last = place.rpartition("/")[2]

        if key != "include" or _NOT_A_FOLDER.search(last):
            patterns.append(place)

        # A folder stands for all that is in it.
        if key == "exclude" or (
            key == "include" and not _NOT_A_FOLDER.search(last)
        ):
            patterns.append(join(place, "**"))

    return tuple(patterns)
