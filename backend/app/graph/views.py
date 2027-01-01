"""What uses a file and what it uses, as the API and MCP give it.

Not for the commit hook: this loads pydantic.
"""

import time
from collections.abc import Iterable, Sequence

from pydantic import BaseModel, Field

from app.graph.service import CodeGraphService, SourceFiles
from app.graph.snapshot import LANGUAGES, DefinitionKey, Snapshot
from app.graph.uses import is_test_path
from app.graph.wording import MAY_BE_INCOMPLETE

MAX_PLACES = 200
"""Lines on each side."""

MAX_DEFINITIONS = 1_000

MAX_NOT_READ = 20

_Found = tuple[str, int, str]
"""A file, a line of it, and the definition used; "" for an import alone."""

_MAY_BE_NEW = " The files are still being read again, so it may be new."

# In the order of LANGUAGES, as ``FileSyntax.language`` has them.
_LANGUAGE_NAMES = ("python", "typescript")


class DefinitionNotFoundError(Exception):
    """A file has no definition of the name that was asked for (HTTP 404)."""


class GraphPlace(BaseModel):
    """One file of a list, and where to look in it."""

    path: str

    lines: list[int] = Field(
        description="Lines of this file. In used_by, where it uses the "
        "definitions, or imports the file; in uses, where the definitions "
        "begin, or 1 for a file that is only imported.",
    )

    names: list[str] = Field(
        description="The definitions that are used. Empty: the file is "
        "imported, and no definition of it is known to be used.",
    )

    is_test: bool


class FileGraph(BaseModel):
    """What uses a file, or one definition of it, and what it uses itself."""

    path: str

    name: str | None = Field(
        description="The definition both lists are narrowed to, with the "
        "members of a class. Null for the whole file.",
    )

    language: str | None = Field(
        description="python, or typescript (also for JavaScript). Null: the "
        "graph does not cover this kind of file, so empty lists say nothing.",
    )

    definitions: list[str] = Field(
        description="What the file defines, such as Class.method. At most "
        f"{MAX_DEFINITIONS:,}.",
    )

    used_by: list[GraphPlace] = Field(
        description="Who uses it: ordinary code first, then tests. Uses in "
        "the file itself are listed only when a name was asked for, and "
        "files that only import it only when none was.",
    )

    uses: list[GraphPlace] = Field(
        description="What it uses of the project.",
    )

    called_by: str | None = Field(
        description="The framework that calls the named definition, such as "
        "@router.post.",
    )

    partly_read: bool = Field(
        description="The file itself was read only in part, or not at all. "
        "False while RIP may still come to it.",
    )

    reading: bool = Field(
        description="RIP is still reading the project: ask again for more.",
    )

    outdated: bool = Field(
        description="The project's files are being read again, and this answer "
        "is from before, so the last edits may be missing. Asking again at "
        "once does not help: that takes as long as reading the files does.",
    )

    complete: bool = Field(
        description="Nothing is missing. If this and reading are both false, "
        "RIP stopped before it had read all files, and asking again at once "
        "does not help.",
    )

    files_missing: int = Field(
        description="How many files were not looked at, at least.",
    )

    truncated: bool = Field(
        description=f"There are more than {MAX_PLACES} places on a side, or "
        "more definitions than are listed.",
    )

    note: str

    not_read: list[str] = Field(
        description="Files that could not be read, and imports that could "
        f"not be followed as path:line. At most {MAX_NOT_READ}, this file's "
        "first.",
    )


def ask_file_graph(
    service: CodeGraphService,
    files: SourceFiles,
    path: str,
    name: str | None,
    *,
    newest: bool = False,
) -> FileGraph:
    """``file_graph`` of a project, asked of the service.

    ``newest`` is for a caller that may just have changed a file: an answer
    from before the question is then ``outdated``. Without it the graph can
    be a moment old. What it does not know may have been written since, so
    the files are looked at once more, unless they were since the question.
    """

    asked = time.perf_counter()
    snapshot = service.snapshot(files, since=asked if newest else None)

    if not newest and not snapshot.reading and _is_unknown(snapshot, path, name):
        snapshot = service.snapshot(files, since=asked)

    return file_graph(snapshot, path, name)


def file_graph(
    snapshot: Snapshot,
    path: str,
    name: str | None,
) -> FileGraph:
    """Ask the graph about a file, or about one definition of it."""

    syntax = snapshot.syntax(path)
    language = _language(path)
    definitions = (
        list(dict.fromkeys(item.qualified_name for item in syntax.definitions))
        if syntax
        else []
    )

    # Of a file that was not read nobody knows which names it has.
    if name is not None and name not in definitions and (syntax or not language):
        raise DefinitionNotFoundError(
            f'There is no definition called "{name}" in {path}.'
            + (_MAY_BE_NEW if snapshot.outdated else ""),
        )

    used_by, more_users = _places(
        _users(snapshot, path, name, definitions),
    )
    uses, more_used = _places(_used(snapshot, path, name))

    return FileGraph(
        path=path,
        name=name,
        language=language,
        definitions=definitions[:MAX_DEFINITIONS],
        used_by=used_by,
        uses=uses,
        called_by=next(
            (
                item.called_by
                for item in (syntax.definitions if syntax else ())
                if item.qualified_name == name and item.called_by
            ),
            None,
        ),
        partly_read=language is not None
        and (
            path in snapshot.partly_read
            or (syntax is None and not (snapshot.reading or snapshot.outdated))
        ),
        reading=snapshot.reading,
        outdated=snapshot.outdated,
        complete=snapshot.missing == 0,
        files_missing=snapshot.missing,
        truncated=more_users
        or more_used
        or len(definitions) > MAX_DEFINITIONS,
        note=MAY_BE_INCOMPLETE,
        not_read=_not_read(snapshot, path),
    )


def _is_unknown(
    snapshot: Snapshot,
    path: str,
    name: str | None,
) -> bool:
    """Whether the graph lacks the file, or the file lacks the name."""

    if _language(path) is None:
        return False

    syntax = snapshot.syntax(path)

    return syntax is None or (
        name is not None
        and all(item.qualified_name != name for item in syntax.definitions)
    )


def _language(
    path: str,
) -> str | None:
    return next(
        (
            name
            for name, language in zip(_LANGUAGE_NAMES, LANGUAGES, strict=True)
            if path.lower().endswith(language.suffixes)
        ),
        None,
    )


def _is_part_of(
    inner: str,
    name: str,
) -> bool:
    """Whether a definition is this one, or a member of it."""

    return inner == name or inner.startswith(f"{name}.")


def _users(
    snapshot: Snapshot,
    path: str,
    name: str | None,
    definitions: Iterable[str],
) -> list[_Found]:
    """The uses from outside: of the file, or of the named definition."""

    found = {
        use
        for item in definitions
        if name is None or _is_part_of(item, name)
        for use in snapshot.uses_of((path, item))
        if use.path != path
        or (name is not None and not _is_part_of(use.inside, name))
    }

    places: list[_Found] = [(use.path, use.line, use.target[1]) for use in found]

    if name is None:
        known = {use.path for use in found}
        places += [
            (importer, line, "")
            for importer, line in snapshot.importers_of(path).items()
            if importer not in known
        ]

    return _tests_last(places)


def _used(
    snapshot: Snapshot,
    path: str,
    name: str | None,
) -> list[_Found]:
    """What is used, by the place where it is defined."""

    targets: set[DefinitionKey] = {
        use.target
        for use in snapshot.uses_in(path)
        if (name is None and use.target[0] != path)
        or (
            name is not None
            and _is_part_of(use.inside, name)
            and not (use.target[0] == path and _is_part_of(use.target[1], name))
        )
    }

    places: list[_Found] = [
        (target, _line_of(snapshot, (target, used)), used)
        for target, used in targets
    ]

    if name is None:
        known = {target for target, _ in targets}
        places += [
            (target, 1, "") for target in snapshot.imported_by(path) - known
        ]

    return _tests_last(places)


def _tests_last(
    places: Iterable[_Found],
) -> list[_Found]:
    return sorted(
        set(places),
        key=lambda place: (is_test_path(place[0]), *place),
    )


def _line_of(
    snapshot: Snapshot,
    key: DefinitionKey,
) -> int:
    syntax = snapshot.syntax(key[0])

    return next(
        (
            item.line
            for item in (syntax.definitions if syntax else ())
            if item.qualified_name == key[1]
        ),
        1,
    )


def _places(
    found: Iterable[_Found],
) -> tuple[list[GraphPlace], bool]:
    """One entry for each file, and whether there were too many lines."""

    places: dict[str, GraphPlace] = {}
    seen: set[tuple[str, int]] = set()

    for path, line, name in found:
        if (path, line) not in seen:
            if len(seen) == MAX_PLACES:
                return list(places.values()), True

            seen.add((path, line))

        place = places.setdefault(
            path,
            GraphPlace(
                path=path,
                lines=[],
                names=[],
                is_test=is_test_path(path),
            ),
        )

        if line not in place.lines:
            place.lines.append(line)

        if name and name not in place.names:
            place.names.append(name)

    return list(places.values()), False


def _not_read(
    snapshot: Snapshot,
    path: str,
) -> list[str]:
    """Paths and lines only: an import as written is a line of code."""

    unread = [
        item.path
        if snapshot.syntax(item.path) is None
        else f"{item.path}:{item.line}"
        for item in snapshot.not_followed
    ]
    found: Sequence[str] = [*snapshot.not_read, *unread]

    # An ignored file, for example, is in no list of the graph.
    if (
        not (snapshot.reading or snapshot.outdated)
        and _language(path) is not None
        and snapshot.syntax(path) is None
    ):
        found = [path, *found]

    own = [item for item in found if item == path or item.startswith(f"{path}:")]

    return list(dict.fromkeys([*own, *found]))[:MAX_NOT_READ]
