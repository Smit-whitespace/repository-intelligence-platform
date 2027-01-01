"""``rip review --staged --impact``: what a staged change may have broken.

``app.graph.impact`` finds the places. This module hands it the two versions
from git, under the same limits as the import rules, and puts the answer into
text and JSON. Everything comes from the index and ``HEAD``: of the working copy
git only says which staged lines it changes. The commit hook never loads this
file. The answer holds names, paths and lines, never code.
"""

import re
import time
from collections.abc import Collection, Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path

from app.graph.aliases import load_aliases
from app.graph.edges import NotFollowed
from app.graph.impact import ChangedFile, Impact, ImpactItem, ImpactPlace, find_impact
from app.graph.snapshot import Readings
from app.graph.syntax import Unreadable
from app.graph.tsconfig import ConfigFiles
from app.graph.typescript_paths import ENDINGS
from app.graph.wording import MAY_BE_INCOMPLETE
from app.review.diff import parse_diff
from app.review.git import (
    StagedPath,
    list_staged,
    repo_root,
    staged_change,
    untracked_files,
)
from app.review.index_files import (
    Contents,
    Tracked,
    Version,
    list_tracked,
    read_blobs,
    unstaged_removed_lines,
)
from app.review.report import (
    ReviewReport,
    impact_failed,
    impact_skipped,
    safe_text,
    terminal_text,
)
from app.review.secrets import added_lines
from app.review.source_files import is_configuration, is_source

TIME_LIMIT = 30.0
"""Seconds until the search stops and says what it did not look at."""

MAX_LINES = 20
MAX_PLACES = 8
"""Of one definition. ``--impact=all`` lifts both limits."""

_NAMED = 3
_COLUMN = 55
_WIDEST = 90
_ALL = "--impact=all"
_NO_SOURCE = "no Python, TypeScript or JavaScript file is staged"
_VERSIONS: tuple[Version, Version] = ("HEAD", "index")
_PACKAGE_KEYS = ("name", "imports")
_CONFIG_KEYS = ("extends", "references", "files", "include", "exclude")
_OPTION_KEYS = ("baseUrl", "paths", "outDir", "declarationDir")
_NOTHING_COMPARED = "RIP could not compare any changed file"
_ORDINALS = (
    "first second third fourth fifth sixth seventh eighth ninth tenth".split()
)
# What the TypeScript reader calls a parameter such as ``{ a, b }``.
_WITHOUT_NAME = re.compile(r'"\{(\d+)\}"')

Row = tuple[str, str]
"""A line in two columns; the second one may be empty."""


# --- finding ------------------------------------------------------------------


@dataclass(frozen=True)
class StagedImpact(Impact):
    """The answer, and what it says nothing about."""

    not_looked_for: str | None = None
    """Why no use was looked for at all, if so."""
    changed_aliases: tuple[str, ...] = ()
    """Staged files that can change where an import of TypeScript leads."""


@dataclass(frozen=True)
class StagedChange:
    """What ``find_impact`` is given: the two versions, as far as RIP may read them."""

    files: list[ChangedFile]
    head: dict[str, str]
    """The changed files as they were."""
    index: Contents
    """Every source file as staged, and the TypeScript configuration."""


def staged_impact(
    repo: Path, readings: Readings | None = None, seconds: float = TIME_LIMIT
) -> StagedImpact:
    """The places that the staged change may have broken, all of them.

    Do not call this with a secret file staged: that blocks the commit, and a
    parser that ends the process must not get in its way. ``readings`` may be
    kept between calls. After ``seconds`` the rest is counted as missing.
    """

    deadline = time.monotonic() + seconds
    root = repo_root(repo)
    staged = list_staged(root)
    aliases = _changed_aliases(root, staged)
    change = read_change(root, staged)

    if change is None:
        return StagedImpact(
            (), (), 0, (), (), (), 0, not_looked_for=_NO_SOURCE, changed_aliases=aliases
        )

    readings = Readings() if readings is None else readings
    texts = change.index.texts
    impact = find_impact(
        change.head,
        texts,
        change.files,
        unstaged_removed_lines(root, [path for path in texts if is_source(path)]),
        readings,
        not_read=change.index.left_out,
        places_per_item=None,
        deadline=deadline,
    )

    not_compared = _not_compared(change, readings)
    is_blind = not impact.items and len(not_compared) == len(change.files)

    return StagedImpact(
        **vars(impact)
        | {
            "untracked": sum(map(is_source, untracked_files(root))),
            "not_compared": not_compared,
            "not_read": tuple(sorted({*impact.not_read, *_unreadable(texts, readings)})),
            "not_followed": _imports_not_followed(impact, change, readings),
        },
        not_looked_for=_NOTHING_COMPARED if is_blind else None,
        changed_aliases=aliases,
    )


def _changed_aliases(root: Path, staged: list[StagedPath]) -> tuple[str, ...]:
    """The staged configuration files that can change where an import leads.

    Of a file that stays in its place, only the settings that ``app.graph``
    reads count. One that is new, gone, moved or not readable always does.
    """

    changed = {path for item in staged for path in item.paths if is_configuration(path)}
    edited = {item.path for item in staged if item.status[0] == "M"} & changed

    if edited:
        old, new = (
            _read(root, list_tracked(root, version), edited).texts
            for version in _VERSIONS
        )
        changed -= {
            path
            for path in edited
            if (before := _import_settings(path, old.get(path))) is not None
            and before == _import_settings(path, new.get(path))
        }

    return tuple(sorted(changed))


def _import_settings(path: str, text: str | None) -> dict[str, object] | None:
    """What ``ConfigFiles`` and ``load_packages`` read; None if it can't be read."""

    files = ConfigFiles({path}, lambda _: text)
    content = files.document(path).content

    if files.problems:
        return None
    if path.rpartition("/")[2] == "package.json":
        return {key: content[key] for key in _PACKAGE_KEYS if key in content}

    options = content.get("compilerOptions")
    found = {key: content[key] for key in _CONFIG_KEYS if key in content}

    if isinstance(options, dict):
        found |= {f"options.{key}": options[key] for key in _OPTION_KEYS if key in options}

    return found


def _unreadable(texts: dict[str, str], readings: Readings) -> set[str]:
    """The files that are no valid code. ``find_impact`` has them among the imports."""

    return {
        path
        for path, text in texts.items()
        if is_source(path) and isinstance(readings.get(path, text), Unreadable)
    }


def _imports_not_followed(
    impact: Impact, change: StagedChange, readings: Readings
) -> tuple[NotFollowed, ...]:
    """Without the files that could not be read, now or before the change."""

    now = _unreadable(change.index.texts, readings)
    before = _unreadable(change.head, readings)

    return tuple(
        item
        for item in impact.not_followed
        if item.path not in now
        and not (item.path in before and item.what.startswith("the version before"))
    )


def read_change(root: Path, staged: list[StagedPath]) -> StagedChange | None:
    """The staged change and the project around it; None without a source file."""

    sources = [item for item in staged if any(map(is_source, item.paths))]

    if not sources:
        return None

    files = _changed_files(root, staged, sources)

    return StagedChange(files, _old_texts(root, files), _staged_texts(root))


def _changed_files(
    root: Path, staged: list[StagedPath], sources: list[StagedPath]
) -> list[ChangedFile]:
    others = [item for item in staged if item not in sources]
    text, _ = staged_change(root, staged, 0, leave_out=others)
    added = {
        file.path: frozenset(line.number for line in added_lines(file))
        for file in parse_diff(text)
    }

    return [
        ChangedFile(
            # A copy leaves the file it came from as it was.
            None if item.status[0] in "AC" else item.old_path or item.path,
            None if item.status[0] == "D" else item.path,
            added.get(item.path, frozenset()),
        )
        for item in sources
    ]


def _old_texts(root: Path, changed: list[ChangedFile]) -> dict[str, str]:
    wanted = {file.old_path for file in changed if file.old_path and is_source(file.old_path)}

    if not wanted:
        return {}

    blobs = list_tracked(root, "HEAD").blobs

    return read_blobs(root, {path: blobs[path] for path in wanted if path in blobs}).texts


def _staged_texts(root: Path) -> Contents:
    """Every tracked source file, and the files that give TypeScript its aliases."""

    tracked = list_tracked(root, "index")
    paths = [*tracked.blobs, *tracked.refused]
    wanted = {path for path in paths if is_source(path)}
    has_typescript = any(path.lower().endswith(ENDINGS) for path in wanted)

    if has_typescript:
        wanted.update(filter(is_configuration, paths))

    found = _read(root, tracked, wanted)

    while has_typescript and (asked := _missing_configuration(paths, found)):
        more = _read(root, tracked, asked)
        found.texts.update(more.texts)
        found.left_out.update(more.left_out)

    return found


def _read(root: Path, tracked: Tracked, wanted: Collection[str]) -> Contents:
    found = read_blobs(
        root, {path: blob for path, blob in tracked.blobs.items() if path in wanted}
    )
    found.left_out.update(
        (path, reason) for path, reason in tracked.refused.items() if path in wanted
    )

    return found


def _missing_configuration(paths: Collection[str], found: Contents) -> set[str]:
    """Files that a configuration extends, which can have any name."""

    asked: set[str] = set()

    def read(path: str) -> str | None:
        if path not in found.texts and path not in found.left_out:
            asked.add(path)
        return found.texts.get(path)

    load_aliases(paths, read)

    return asked


def _not_compared(change: StagedChange, readings: Readings) -> tuple[str, ...]:
    """The changed files of which one of the two versions was not read."""

    def is_read(path: str | None, texts: dict[str, str]) -> bool:
        if path is None or not is_source(path):
            return True
        text = texts.get(path)
        known = None if text is None else readings.get(path, text)
        return known is not None and not isinstance(known, Unreadable)

    return tuple(
        sorted(
            file.path or file.old_path or ""
            for file in change.files
            if not is_read(file.old_path, change.head)
            or not is_read(file.path, change.index.texts)
        )
    )


# --- text -----------------------------------------------------------------------


def render_impact(impact: StagedImpact, *, show_all: bool) -> str:
    """The list for a terminal: at most ``MAX_LINES`` lines unless ``show_all``."""

    notes = _notes(impact, show_all)
    rows: list[Row]

    if impact.items:
        head = "CHECK THESE: something changed and these places were not updated"
        rows = [(head, ""), ("", "")]
        rows += (
            [row for item in impact.items for row in _block(item, len(item.places))]
            if show_all
            else _fitted(impact.items, MAX_LINES - len(rows) - len(notes))
        )
    else:
        rows = [(f"Uses of the changed code: {_all_clear(impact)}.", "")]

    if show_all and impact.others:
        rows += [("Changed inside only:", ""), ("", "")]
        rows += [row for item in impact.others for row in _block(item, len(item.places))]

    return "\n".join([*_in_columns(rows), *notes]) + "\n"


def _all_clear(impact: StagedImpact) -> str:
    """What an empty list means, never more than what was looked at."""

    if impact.not_looked_for:
        return f"not looked for, because {impact.not_looked_for}"

    is_whole = not (
        impact.missing
        or impact.not_read
        or impact.not_compared
        or impact.untracked
        or impact.partly_read
        or impact.not_followed
    )
    where = "" if is_whole else "in the files RIP looked at, "

    return f"{where}nothing removed is still used, and no call needs to change"


def _fitted(items: Sequence[ImpactItem], room: int) -> list[Row]:
    """As many definitions as fit, each with a place, and then more places."""

    def is_too_long(counts: list[int]) -> bool:
        length = sum(
            len(_block(item, count)) for item, count in zip(items, counts, strict=False)
        )
        return length + (2 if len(counts) < len(items) else 0) > room

    counts = [1] * len(items)

    while len(counts) > 1 and is_too_long(counts):
        counts.pop()

    for position, item in enumerate(items[: len(counts)]):
        for count in range(min(MAX_PLACES, len(item.places)), 1, -1):
            more = [*counts[:position], count, *counts[position + 1 :]]

            if not is_too_long(more):
                counts = more
                break

    rows = [
        row for item, count in zip(items, counts, strict=False) for row in _block(item, count)
    ]

    if left := items[len(counts) :]:
        places = sum(len(item.places) + item.more for item in left)
        rows += [
            (
                f"  {_count(len(left), 'more changed definition')} with "
                f"{_count(places, 'place')}. {_lists(len(left))}",
                "",
            ),
            ("", ""),
        ]

    return rows


def _block(item: ImpactItem, count: int) -> list[Row]:
    """One definition with ``count`` of its places, and a blank line."""

    inside = item.what == "changed inside"
    through = f" (through {item.through})" if item.through else ""
    more = len(item.places) - count + item.more
    # ``Store(...): "path" is now called "folder"`` reads better than without.
    joint = ":" if item.what.startswith('"') else ""
    said = "" if inside else f"{joint} {_said(item.what)}"
    rows = [(f"  {item.name}{said}{through}", item.path)]

    if item.called_by:
        rows.append((f"      also called by the framework ({item.called_by})", ""))

    rows += [
        (f"      {place.path}:{place.line}", _note(item, place, is_first=number == 0))
        for number, place in enumerate(item.places[:count])
    ]

    if more:
        rows.append((f"      and {_count(more, 'more place')}", ""))
    if item.already_updated:
        rows.append(
            (f"      Also changed in this commit: {_count(item.already_updated, 'place')}", "")
        )

    return [*rows, ("", "")]


def _note(item: ImpactItem, place: ImpactPlace, *, is_first: bool) -> str:
    notes = []

    # Of a related method, the first place is where it is defined.
    if item.through and is_first and (place.path, place.inside) == (item.path, item.name):
        notes.append("the method itself, not changed")
    if place.is_import:
        notes.append("imports it")
    if place.more_uses:
        notes.append(f"{_count(place.more_uses, 'more use')} in this file")
    if place.note:
        notes.append(place.note)

    return "; ".join(notes)


def _said(what: str) -> str:
    """What changed; a parameter without a name is told by its place."""

    def by_place(match: re.Match[str]) -> str:
        number = int(match[1])
        if 1 <= number <= len(_ORDINALS):
            return f"its {_ORDINALS[number - 1]} parameter"
        return f"its parameter number {number}"

    return _WITHOUT_NAME.sub(by_place, what)


def _notes(impact: StagedImpact, show_all: bool) -> list[str]:
    """The lines below the list, the closing sentence included."""

    notes: list[str] = []
    unsure = {f"{item.path}:{item.line}" for item in impact.not_followed}
    unsure.update(impact.partly_read)

    if show_all:
        notes += _listed("Test files that import the changed files", impact.tests)
        notes += _listed("Changed files RIP could not compare", impact.not_compared)
        notes += _listed("Files RIP could not read", impact.not_read)
        notes += _listed("Read only in part, or with an import RIP could not follow", unsure)
    else:
        if impact.others:
            notes.append(_changed_inside(impact))
        if impact.tests:
            notes.append(
                f"Test files that import the changed files: {len(impact.tests)} "
                f"({_lists(len(impact.tests), end='')})"
            )
        if impact.not_compared:
            pointer = _pointer(impact.not_compared)
            notes.append(
                f"Changed files RIP could not compare: {_some(impact.not_compared)}"
                + (f" ({pointer})" if pointer else "")
            )
        if unsure:
            files = len({item.path for item in impact.not_followed} | {*impact.partly_read})
            notes.append(
                "Read only in part, or with an import RIP could not follow: "
                f"{_count(files, 'file')} ({_lists(files, end='')})"
            )

    if not_looked_at := _not_looked_at(impact, show_all):
        notes.append(f"Not looked at: {', '.join(not_looked_at)}.")
    if impact.changed_aliases:
        paths = impact.changed_aliases
        pointer = _pointer(paths)
        names = (
            ", ".join(map(terminal_text, paths))
            if show_all
            else _some(paths) + (f"; {pointer}" if pointer else "")
        )
        notes.append(
            f"Not checked: whether a change to import aliases broke an import ({names})"
        )

    # There is no list to be incomplete if there was nothing to look for.
    return notes if impact.not_looked_for == _NO_SOURCE else [*notes, MAY_BE_INCOMPLETE]


def _some(paths: Sequence[str]) -> str:
    """The first few of these paths, and how many more there are."""

    more = len(paths) - _NAMED

    return ", ".join(map(terminal_text, paths[:_NAMED])) + (f" and {more} more" if more > 0 else "")


def _pointer(paths: Collection[str]) -> str:
    """Where to see the paths that ``_some`` leaves out, if it does."""

    return _lists(len(paths), end="") if len(paths) > _NAMED else ""


def _changed_inside(impact: Impact) -> str:
    count = len(impact.others)
    noun = "other definition" if impact.items else "definition"
    used = ""

    # Without a place nothing is said: RIP can't know that nobody uses it.
    if impact.other_places:
        verb = "uses" if impact.other_places == 1 else "use"
        used = f"; {_count(impact.other_places, 'place')} {verb} {'it' if count == 1 else 'them'}"

    return f"{_count(count, noun)} changed inside only{used}. {_lists(count)}"


def _not_looked_at(impact: Impact, show_all: bool) -> list[str]:
    # Those among the changed files have a line of their own.
    unread = {*impact.not_read} - (set() if show_all else {*impact.not_compared})
    parts = []

    if impact.untracked:
        parts.append(_count(impact.untracked, "untracked file"))
    if unread:
        # With ``show_all`` they are listed by name.
        pointer = _pointer(unread)
        more = f"; {pointer}" if pointer else ""
        names = "" if show_all else f" ({_some(sorted(unread))}{more})"
        parts.append(f"{_count(len(unread), 'file')} RIP could not read{names}")
    if impact.missing:
        parts.append(f"{_count(impact.missing, 'file')} for lack of time")

    return parts


def _listed(what: str, places: Collection[str]) -> list[str]:
    return [f"{what}:", *(f"  {terminal_text(place)}" for place in sorted(places))] if places else []


def _lists(count: int, end: str = ".") -> str:
    return f"{_ALL} lists {'it' if count == 1 else 'them'}{end}"


def _count(number: int, noun: str) -> str:
    return f"{number} {noun}" if number == 1 else f"{number} {noun}s"


def _in_columns(rows: Iterable[Row]) -> list[str]:
    safe = [(terminal_text(left), terminal_text(right)) for left, right in rows]
    widths = [len(left) + 2 for left, right in safe if right]
    column = max([_COLUMN, *(width for width in widths if width <= _WIDEST)])

    return [
        f"{f'{left}  ':<{column}}{right}" if right else left for left, right in safe
    ]


# --- JSON -------------------------------------------------------------------------


def impact_data(impact: StagedImpact) -> dict[str, object]:
    """The whole list as data, with nothing left out for its length."""

    return {
        "items": [_item_data(item) for item in impact.items],
        "others": [_item_data(item) for item in impact.others],
        "other_places": impact.other_places,
        "tests": _safe(impact.tests),
        # Not the import as written: that is a line of code.
        "not_followed": [
            {"path": safe_text(item.path), "line": item.line} for item in impact.not_followed
        ],
        "partly_read": _safe(impact.partly_read),
        "missing": impact.missing,
        "untracked": impact.untracked,
        "not_read": _safe(impact.not_read),
        "not_compared": _safe(impact.not_compared),
        "not_looked_for": impact.not_looked_for,
        "changed_aliases": _safe(impact.changed_aliases),
        "may_be_incomplete": MAY_BE_INCOMPLETE,
    }


def impact_or_error(
    report: ReviewReport, repo: Path, readings: Readings | None = None
) -> tuple[dict[str, object] | None, str | None]:
    """The data, or why there is none: for the app and MCP, and never an exception."""

    if reason := impact_skipped(report):
        return None, reason
    try:
        return impact_data(staged_impact(repo, readings)), None
    except Exception as error:
        return None, impact_failed(error)


def _item_data(item: ImpactItem) -> dict[str, object]:
    return {
        "path": safe_text(item.path),
        "name": safe_text(item.name),
        "what": safe_text(_said(item.what)),
        "places": [
            {
                "path": safe_text(place.path),
                # A masked path would open the wrong file, or none.
                "path_hidden": safe_text(place.path) != place.path,
                "line": place.line,
                "inside": safe_text(place.inside),
                "note": place.note,
                "is_import": place.is_import,
                "more_uses": place.more_uses,
            }
            for place in item.places
        ],
        "more": item.more,
        "already_updated": item.already_updated,
        "through": _safe_or_none(item.through),
        "called_by": _safe_or_none(item.called_by),
    }


def _safe(texts: Iterable[str]) -> list[str]:
    return [safe_text(text) for text in texts]


def _safe_or_none(text: str | None) -> str | None:
    return None if text is None else safe_text(text)
