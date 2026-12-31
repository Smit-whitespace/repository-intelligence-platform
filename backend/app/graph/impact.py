"""What a change may have broken: the places that weren't updated.

Works on texts and line numbers alone, with no git and no printing. The
staged version is the only one looked at; the working copy only gives a
place its note. The result holds names, paths and lines, never code.

The lists can miss a place and say so in ``missing``, ``not_read``,
``not_followed`` and ``partly_read``. ``call_change.py``,
``impact_calls.py`` and ``impact_removed.py`` name what is not seen.
"""

from collections.abc import Collection, Iterable, Mapping
from dataclasses import dataclass

from app.graph.call_change import call_change
from app.graph.edges import NotFollowed
from app.graph.impact_calls import changed_calls
from app.graph.impact_project import Affected, ChangedFile, Project
from app.graph.impact_removed import removed_and_used
from app.graph.snapshot import Readings
from app.graph.uses import Use, is_test_path

__all__ = [
    "ChangedFile",
    "Impact",
    "ImpactItem",
    "ImpactPlace",
    "call_change",
    "find_impact",
]

PLACES_PER_ITEM = 8

_FIXED_LATER = "changed in your working copy, not staged"


@dataclass(frozen=True)
class ImpactPlace:
    path: str
    line: int
    inside: str
    note: str | None
    # For a removed name, which has one place per file: whether that is
    # its import, and how many more uses the file has.
    is_import: bool = False
    more_uses: int = 0


@dataclass(frozen=True)
class ImpactItem:
    """One changed definition; ``path`` is the old one if it is gone."""

    path: str
    name: str
    what: str
    places: tuple[ImpactPlace, ...]
    more: int
    already_updated: int
    through: str | None
    called_by: str | None = None


@dataclass(frozen=True)
class Impact:
    items: tuple[ImpactItem, ...]
    """Removed names first, then changed calls, each with a place."""

    others: tuple[ImpactItem, ...]
    """Definitions that changed inside only."""

    other_places: int
    tests: tuple[str, ...]
    not_followed: tuple[NotFollowed, ...]
    partly_read: tuple[str, ...]
    missing: int
    untracked: int = 0
    not_read: tuple[str, ...] = ()
    not_compared: tuple[str, ...] = ()
    """Changed files without a readable version on one of the two sides.

    Like ``untracked``, set by the caller.
    """


def find_impact(
    head: Mapping[str, str],
    index: Mapping[str, str],
    changed: list[ChangedFile],
    unstaged: Mapping[str, set[int]],
    readings: Readings,
    *,
    not_read: Collection[str] = (),
    places_per_item: int | None = PLACES_PER_ITEM,
    deadline: float | None = None,
) -> Impact:
    """Find the uses of what changed that this change did not touch.

    ``head`` has the old text of the changed files and ``index`` the
    staged text of every source file and of tsconfig.json files.
    ``unstaged`` has the staged lines that the working copy changes,
    ``not_read`` source files without a text, and ``deadline`` is a
    ``time.monotonic()``. ``places_per_item=None`` lists every place.
    """

    project = Project(
        head,
        index,
        changed,
        readings,
        not_read=not_read,
        deadline=deadline,
    )
    removed = removed_and_used(project)
    calls, inside = changed_calls(project)

    places = _Places(project.changed, unstaged, places_per_item)

    return Impact(
        items=_in_order(
            (item, shown)
            for item in (*removed, *calls)
            if (shown := places.item(item)).places
        ),
        others=_in_order(
            (item, places.item(item, count_updated=False)) for item in inside
        ),
        other_places=len(
            {(use.path, use.line) for item in inside for use in item.uses},
        ),
        tests=project.now.tests_importing(
            [file.path for file in project.changed if file.path is not None],
        ),
        not_followed=project.not_followed(
            {(use.path, use.line) for item in removed for use in item.uses},
        ),
        partly_read=project.now.partly_read,
        missing=project.missing,
        not_read=project.not_read(),
    )


class _Places:
    """Turns uses into the places to show."""

    def __init__(
        self,
        changed: Iterable[ChangedFile],
        unstaged: Mapping[str, set[int]],
        limit: int | None,
    ) -> None:
        self._added = {
            file.path: file.added for file in changed if file.path is not None
        }
        self._unstaged = unstaged
        self._limit = limit

    def _is_updated(
        self,
        use: Use,
    ) -> bool:
        return _touches(use, self._added.get(use.path, frozenset()))

    def item(
        self,
        affected: Affected,
        *,
        count_updated: bool = True,
    ) -> ImpactItem:
        uses = [
            use
            for use in affected.uses
            if use not in affected.fitting or self._is_updated(use)
        ]
        found = (
            _one_per_file(uses)
            if affected.is_removed
            else _one_per_line(uses)
        )
        waiting = [
            (use, more)
            for use, more in found
            # What still names something that is gone is not updated.
            if affected.is_removed
            or not count_updated
            or not self._is_updated(use)
        ]
        shown = waiting[: self._limit]

        return ImpactItem(
            path=affected.path,
            name=affected.name,
            what=affected.what,
            places=tuple(
                ImpactPlace(
                    path=use.path,
                    line=use.line,
                    inside=use.inside,
                    note=(
                        _FIXED_LATER
                        if _touches(use, self._unstaged.get(use.path, set()))
                        else None
                    ),
                    is_import=use.kind == "import",
                    more_uses=more,
                )
                for use, more in shown
            ),
            more=len(waiting) - len(shown),
            already_updated=len(found) - len(waiting),
            through=affected.through,
            called_by=affected.called_by,
        )


def _touches(
    use: Use,
    lines: Collection[int],
) -> bool:
    return any(line in lines for line in range(use.line, use.end_line + 1))


def _sorted(
    uses: Iterable[Use],
) -> list[Use]:
    """Ordinary code first, then tests."""

    return sorted(
        uses,
        key=lambda use: (
            is_test_path(use.path),
            use.path,
            use.line,
            use.end_line,
        ),
    )


def _one_per_line(
    uses: Iterable[Use],
) -> list[tuple[Use, int]]:
    found: dict[tuple[str, int], Use] = {}

    for use in _sorted(uses):
        # The longest one last: a call has more lines than its name.
        found[use.path, use.line] = use

    return [(use, 0) for use in found.values()]


def _one_per_file(
    uses: Iterable[Use],
) -> list[tuple[Use, int]]:
    """The import, or else the first use, and how many more there are."""

    files: dict[str, list[Use]] = {}

    for use in _sorted(uses):
        files.setdefault(use.path, []).append(use)

    found = []

    for items in files.values():
        others = [use for use in items if use.kind != "import"]
        importing = next(
            (use for use in items if use.kind == "import"),
            None,
        )
        found.append(
            (importing, len(others))
            if importing is not None
            else (others[0], len(others) - 1),
        )

    return found


def _in_order(
    found: Iterable[tuple[Affected, ImpactItem]],
) -> tuple[ImpactItem, ...]:
    """Removed names first; in each group, what only tests use last."""

    return tuple(
        item
        for _, item in sorted(
            found,
            key=lambda pair: (
                not pair[0].is_removed,
                # Ordinary code comes first in an item, if there is any.
                all(is_test_path(place.path) for place in pair[1].places[:1]),
                pair[1].path,
                pair[1].name,
                pair[1].what,
                pair[1].through or "",
            ),
        )
    )
