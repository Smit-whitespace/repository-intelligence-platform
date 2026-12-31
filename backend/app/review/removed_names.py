"""RIP-G1: a commit removes something that another file still imports.

A look at the removed lines comes first. Only if one of them may have been a
definition or an import, or if a source file is gone, are the files compared,
with ``app.graph``. Then git finds the staged files that say a removed name, and
those are parsed to see whether an import really leads to it. Everything else in
the repository stays closed, so ``rip review --staged --impact`` finds more.

Known limits, on purpose:

- Methods, and names used through ``import * as x`` in TypeScript.
- What gets the name under another one from a file in between. That file is found.
- A name that many files have, such as ``Path``, and that a file no longer passes
  on: only files that also say the name of that file's module are looked at.
"""

import json
import re
from collections.abc import Callable, Collection, Iterable, Iterator, Mapping
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import TYPE_CHECKING

from app.core.security.secret_files import is_secret_like_name
from app.review.diff import FileDiff
from app.review.git import StagedPath, grep_index
from app.review.import_rules import SourceFiles, Sources, is_source
from app.review.models import Finding
from app.review.report import SKIPPED_FOR_SECRET, NotRun
from app.review.secrets import check_secret_files

if TYPE_CHECKING:
    from app.graph.edges import ImportEdge, NotFollowed
    from app.graph.syntax import FileSyntax

CHECK_NAME = "removed names"

MAX_FILES = 200
"""The most files that are parsed because they say a removed name."""

FEW_FILES = 50
"""With more, a name that was only passed on is looked for beside its module."""

_NAMES_SHOWN = 3
_TOO_MANY = NotRun(CHECK_NAME, "too many files mention them")
_NO_PARSER = NotRun(f"{CHECK_NAME} in TypeScript", "the parser could not load")
_PARTLY_READ = "read only in part"
_BEFORE = "the version before this change: {}"

# These patterns are run on any line that anyone commits, so none of them may
# try the same characters again and again.
_DEFINES = re.compile(
    r"""
    (?:async|def|class|type|import|from|export|const|let|var|function|abstract
      |interface|enum|declare|namespace|module)\b
    | [\w$][\w$.]*+\s*+(?::(?!$)|,|=(?!=))   # an assignment
    | [(\[*][^=]*+=(?!=)                      # one to several names
    | \}\s*+from\b
    """,
    re.VERBOSE,
)
_NAME = r"(?:type\s++(?!as\b))?[\w$]++(?:\s++as\s++[\w$]++)?"
_LISTS = re.compile(rf"\s++({_NAME})(?:\s*+,\s*+(?:{_NAME})?)*+\s*+(?:$|[)}}\\]|\#|//)")
"""A line of the names between ( ) or { } in an import or an export."""

_STATEMENTS = frozenset(
    {"pass", "break", "continue", "return", "raise", "yield", "else", "try", "finally", "debugger"}
)


def _may_remove(line: str) -> bool:
    """Whether a removed line may have been a definition or an import."""

    if _DEFINES.match(line):
        return True

    listed = _LISTS.match(line)
    return listed is not None and listed[1] not in _STATEMENTS


@dataclass(frozen=True)
class RemovedCheck:
    findings: list[Finding] = field(default_factory=list)
    not_read: "list[NotFollowed]" = field(default_factory=list)
    not_run: list[NotRun] = field(default_factory=list)


def check_removed_names(
    repo: Path,
    staged: list[StagedPath],
    files: list[FileDiff],
    sources: Sources | None = None,
) -> RemovedCheck:
    """The files that import what the staged change removes.

    ``sources`` is given if another check reads the same files.
    """

    paths = _may_lose_names(staged, files)

    if not paths:
        return RemovedCheck()

    if check_secret_files(staged):
        return RemovedCheck(not_run=[NotRun(CHECK_NAME, SKIPPED_FOR_SECRET)])

    return _Check(repo, sources or Sources(repo, staged)).run(paths)


def _may_lose_names(staged: list[StagedPath], files: list[FileDiff]) -> list[str]:
    """The old paths of the files that may have lost a name. Nothing is parsed."""

    lines_lost = {
        file.path
        for file in files
        # Of a "binary" file, git shows no lines. An attribute can say so of any.
        if file.is_binary
        or is_source(file.path)
        and any(
            line.side == "removed" and _may_remove(line.text)
            for hunk in file.hunks
            for line in hunk.lines
        )
    }

    return [
        path
        for item in staged
        # A copy leaves the file it came from as it was.
        if item.status[0] not in "AC"
        and is_source(path := item.old_path or item.path)
        # A link in the place of a file ("T") can't be told from its lines.
        and (item.status[0] in "DRT" or item.path in lines_lost)
    ]


@dataclass(frozen=True)
class _Lost:
    """A file that lost names, or is gone."""

    path: str
    """Its path before the change."""
    at: str
    """The file that imports of it reach now, or ``path`` if there is none."""
    old: "FileSyntax"
    new: "FileSyntax | None"
    shown: Mapping[str, str]
    """Each name that others can't import any more, and what to call it."""
    passed_on: frozenset[str]
    """Those of them that came from elsewhere. ``*`` stands for unknown ones."""

    @property
    def is_gone(self) -> bool:
        return self.new is None

    @property
    def defined(self) -> set[str]:
        return self.shown.keys() - self.passed_on


Place = tuple[int, int, str | None]
"""The lines and the name of an import."""


class _Check:
    def __init__(self, repo: Path, sources: Sources) -> None:
        self._repo = repo
        self._sources = sources
        self._index = sources.version("index", ())
        self._not_read: list[NotFollowed] = []
        self._lacks_parser = False

    def run(self, paths: list[str]) -> RemovedCheck:
        head = self._sources.version("HEAD", paths)
        lost = self._lost(head, paths)
        findings: list[Finding] = []
        not_run: list[NotRun] = []

        if lost:
            importers = self._mentioning(lost)

            if len(importers) > MAX_FILES:
                not_run.append(_TOO_MANY)
            else:
                findings = self._findings(lost, importers)

        if self._lacks_parser:
            not_run.append(_NO_PARSER)

        return RemovedCheck(
            findings,
            sorted(set(self._not_read), key=lambda item: (item.path, item.what)),
            not_run,
        )

    # --- what was removed ---------------------------------------------------------

    def _lost(self, head: SourceFiles, paths: list[str]) -> list[_Lost]:
        from app.graph.module_names import same_module

        now = {
            path: path
            if path in self._index.paths
            else same_module(path, self._index.paths) or path
            for path in paths
        }
        self._index.load([at for at in now.values() if at in self._index.paths])
        found: list[_Lost] = []

        for path, at in now.items():
            old = head.syntax(path)
            new = self._index.syntax(at)

            self._note_unread(head, path, _BEFORE)

            if at in self._index.paths:
                self._note_unread(self._index, at, "{}")

                if new is None:
                    continue

            if old is not None:
                item = _compared(path, at, old, new)

                if item.is_gone or item.shown or item.passed_on:
                    found.append(item)

        return found

    def _note_unread(self, files: SourceFiles, path: str, how: str) -> None:
        from app.graph.edges import NotFollowed

        if reason := files.why_unread(path):
            self._not_read.append(NotFollowed(path, 0, how.format(reason)))
        elif path in files.paths and files.syntax(path) is None:
            self._lacks_parser = True

    # --- who may import it ----------------------------------------------------------

    def _mentioning(self, lost: list[_Lost]) -> list[str]:
        """The staged files that say a removed name, found without parsing any."""

        defined: set[str] = set()
        passed_on: set[str] = set()
        modules: set[str] = set()

        for item in lost:
            defined |= item.defined
            passed_on |= item.passed_on - {"*"}

            # Such an import may name the file and nothing in it.
            if item.is_gone or "default" in item.shown or "*" in item.passed_on:
                defined |= self._module_words(item)

            if item.passed_on:
                modules |= self._module_words(item)

        # A Python file imports nothing from TypeScript, nor the other way round.
        languages = {item.old.language == "python" for item in lost}
        found = self._grep(defined - {"default"}, languages)
        others = self._grep(passed_on - defined - {"default"}, languages) - found

        if len(others) > FEW_FILES:
            # In the folder of an __init__.py or index file, "." means that file.
            folders = tuple(
                f"{folder}/"
                for item in lost
                if item.passed_on
                for folder, _, name in [item.at.rpartition("/")]
                if folder and name.startswith(("__init__.", "index."))
            )
            beside = self._grep(modules, languages)
            others = {
                path for path in others if path in beside or path.startswith(folders)
            }

        return sorted(found | others)

    def _grep(self, words: Collection[str], in_python: Collection[bool]) -> set[str]:
        secret = [
            path
            for path in self._index.paths
            if is_source(path) and is_secret_like_name(path.rpartition("/")[2].rstrip(" ."))
        ]

        return {
            path
            for path in grep_index(self._repo, sorted(words), leave_out=sorted(secret))
            if path.endswith(".py") in in_python
        }

    def _module_words(self, item: _Lost) -> set[str]:
        """What an import of a file may call it."""

        from app.graph.module_names import module_name

        folder = item.path.removesuffix("__init__.py")

        # The folder is still a package, so only what was in the file matters.
        if item.is_gone and folder != item.path and self._has_files(folder):
            return set()

        words = {module_name(item.path), module_name(item.at)}

        if item.old.language == "typescript":
            if item.at.rpartition("/")[2].startswith("index."):
                words |= {
                    f"{quote}{text}{quote}" for quote in "\"'" for text in (".", "./", "..", "../")
                }
                words.add("./index")
            words |= self._package_name(item.at)

        return words - {""}

    def _has_files(self, folder: str) -> bool:
        return any(path.startswith(folder) for path in self._index.paths)

    def _package_name(self, path: str) -> set[str]:
        """The name of the workspace package that a file is in."""

        while path:
            path = path.rpartition("/")[0]
            package = f"{path}/package.json" if path else "package.json"

            if package in self._index.paths:
                self._index.load([package])

                try:
                    name = json.loads(self._index.text(package) or "{}").get("name")
                except (ValueError, AttributeError, RecursionError):
                    return set()

                return {name} if isinstance(name, str) and "\n" not in name else set()

        return set()

    # --- who does import it ----------------------------------------------------------

    def _findings(self, lost: list[_Lost], importers: list[str]) -> list[Finding]:
        self._index.load(importers)

        for path in importers:
            self._note_unread_importer(path)

        old = {item.at: replace(item.old, path=item.at) for item in lost}
        before = _by_file(self._index.follow(importers, old).edges)
        problems = self._index.alias_problems
        now = _by_file(self._index.follow(importers).edges)
        problems += self._index.alias_problems

        if problems and any(
            self._may_be_an_alias(path, lost, before.get(path, {})) for path in importers
        ):
            self._not_read.extend(problems)

        broken = [
            _Broken(path, item, line, name)
            for path in importers
            if (syntax := self._index.syntax(path))
            for item in lost
            for line, name in _Imports(
                syntax, item, before.get(path, {}), now.get(path, {}), self._index
            ).broken()
        ]
        by_place: dict[tuple[str, str], list[_Broken]] = {}

        for one in self._without_guarded(broken, old):
            by_place.setdefault((one.path, one.lost.path), []).append(one)

        return sorted(
            map(_finding, by_place.values()),
            key=lambda item: (item.path, item.line or 0, item.message),
        )

    def _may_be_an_alias(
        self, path: str, lost: list[_Lost], before: "Mapping[Place, set[str]]"
    ) -> bool:
        """Whether an import that led nowhere may mean what was removed.

        Only the configuration of TypeScript can tell, and it has a problem.
        """

        from app.graph.module_names import module_name

        syntax = self._index.syntax(path)

        if syntax is None or syntax.language != "typescript":
            return False

        return any(
            ref.name in item.shown
            or (item.is_gone and ref.module.rpartition("/")[2] == module_name(item.path))
            for ref in syntax.imports
            if not ref.module.startswith(".")
            and (ref.line, ref.end_line, ref.name) not in before
            for item in lost
            if item.old.language == "typescript"
        )

    def _without_guarded(
        self, broken: "list[_Broken]", old: "Mapping[str, FileSyntax]"
    ) -> "list[_Broken]":
        """Leave out what the importing file goes on without."""

        from app.graph.guards import Guards, Version

        paths = self._index.paths

        def judge(read: "Callable[[str], FileSyntax | None]") -> list[_Broken]:
            guards = Guards(
                before=Version(paths | old.keys(), lambda path: old.get(path) or read(path)),
                now=Version(paths, read),
            )
            return [
                one
                for one in broken
                if not guards.goes_on_without(
                    one.path, one.lost.at, None if one.lost.is_gone else one.name
                )
            ]

        return self._index.settled(judge) if broken else []

    def _note_unread_importer(self, path: str) -> None:
        # Of a file read in part, the imports are nearly always found.
        if self._index.syntax(path) is None:
            self._note_unread(self._index, path, "{}")


@dataclass(frozen=True)
class _Broken:
    """An import, or a use through a module, of something that is gone."""

    path: str
    lost: _Lost
    line: int
    name: str | None
    """None if the import is of the whole file."""


def _compared(path: str, at: str, old: "FileSyntax", new: "FileSyntax | None") -> _Lost:
    from app.graph.removed import dropped_names, lost_names, removed_definitions

    passed_on = dropped_names(old, new)
    shown = {name: name for name in sorted(passed_on - {"*"})}

    for definition in removed_definitions(old, new):
        # Whether a method can still be called, only --impact can tell.
        if "." not in definition.qualified_name:
            for name in lost_names(old, new, definition):
                shown[name] = definition.qualified_name if name == "default" else name
                passed_on -= {name}

    return _Lost(path, at, old, new, shown, passed_on)


def _by_file(edges: "Iterable[ImportEdge]") -> dict[str, dict[Place, set[str]]]:
    """The files that each import leads to, by the importing file."""

    found: dict[str, dict[Place, set[str]]] = {}

    for edge in edges:
        place = (edge.line, edge.end_line, edge.name)
        found.setdefault(edge.path, {}).setdefault(place, set()).add(edge.target)

    return found


class _Imports:
    """The imports in one staged file that lead to one file that lost names."""

    def __init__(
        self,
        syntax: "FileSyntax",
        lost: _Lost,
        before: Mapping[Place, set[str]],
        now: Mapping[Place, set[str]],
        index: SourceFiles,
    ) -> None:
        self._syntax = syntax
        self._lost = lost
        self._index = index
        self._leading = {
            place: (before.get(place, set()), now.get(place, set()))
            for place in {**before, **now}
            if lost.at in before.get(place, ()) or lost.at in now.get(place, ())
        }

    def broken(self) -> list[tuple[int, str | None]]:
        """The line and the name of each import that fails now.

        The name is None for one of the whole file.
        """

        from app.graph.module_names import is_module_gone

        found: set[tuple[int, str | None]] = set()

        for (line, _, name), (before, now) in self._leading.items():
            if self._is_lost(name, before, now):
                found.add((line, name))
            elif self._lost.is_gone and is_module_gone(
                self._lost.at, name, before, now, self._index.paths
            ):
                found.add((line, None))

        if not self._lost.is_gone:
            found.update(self._through_the_module())

        return sorted(found, key=lambda item: (item[0], item[1] or ""))

    def _is_lost(self, name: str | None, before: set[str], now: set[str]) -> bool:
        from app.graph.removed import offers

        if name is None or name == "*":
            return False

        if name in self._lost.shown:
            return not any(self._has(path, name, path in before) for path in now)

        # An ``export *`` or ``import *`` went that led to a file with the name.
        return (
            "*" in self._lost.passed_on
            and self._lost.new is not None
            and not offers(self._lost.new, name)
            and bool(before - now)
        )

    def _has(self, path: str, name: str, was_there: bool) -> bool:
        """Whether a file that the import reaches now gives it the name.

        A file on the way there says the name too, so it counts only if it
        defines the name itself or the import did not reach it before.
        """

        from app.graph.module_names import module_name
        from app.graph.removed import offers

        if path == self._lost.at:
            return False

        # ``from a import b`` for the module a/b.py.
        if path.endswith(".py") and module_name(path) == name:
            return True

        syntax = self._index.syntax(path)

        if syntax is None:
            return not was_there

        return offers(syntax if not was_there else replace(syntax, imports=()), name)

    def _through_the_module(self) -> Iterator[tuple[int, str]]:
        """Uses such as ``tokens.count`` after ``from app import tokens``."""

        from app.graph.module_names import module_name

        module = module_name(self._lost.at)
        places = {(line, name) for line, _, name in self._leading}

        for ref in self._syntax.imports:
            said = ref.module.rpartition(".")[2] if ref.name is None else ref.name

            if (ref.line, ref.name) not in places or said != module:
                continue

            start = ref.alias or ref.name or ref.module

            for use, line in self._syntax.module_uses:
                name = use.removeprefix(f"{start}.").partition(".")[0]

                if use.startswith(f"{start}.") and name in self._lost.shown:
                    yield line, name


def _finding(broken: list[_Broken]) -> Finding:
    """One finding for all that a file imports from one other file."""

    first = broken[0]
    lost = first.lost
    names = list(
        dict.fromkeys(
            _called(lost.shown.get(one.name, one.name)) for one in broken if one.name
        )
    )

    return Finding(
        "RIP-G1",
        first.path,
        first.line,
        "current",
        f"uses {_listed(names)}, which this commit removes from {lost.path}"
        if names
        else f"imports {lost.path}, which this commit removes",
        informational=True,
        can_accept=False,
    )


def _called(name: str) -> str:
    return "the default export" if name == "default" else name


def _listed(names: list[str]) -> str:
    if len(names) > _NAMES_SHOWN:
        names = [*names[: _NAMES_SHOWN - 1], f"{len(names) - _NAMES_SHOWN + 1} more"]

    return " and ".join(filter(None, (", ".join(names[:-1]), names[-1])))
