"""The impact list for an agent: bounded, with what is left out counted.

A client that cuts a long answer could lose the findings with it. The
command and the page give the whole list.
"""

from typing import Any, cast

MAX_ITEM_PLACES = 200
"""Over all ``items``: the places to check."""

MAX_OTHER_PLACES = 100
"""Over all ``others``, which changed inside only."""


def bounded_impact(
    data: dict[str, object],
) -> dict[str, object]:
    """The same data with fewer places; ``more`` of an entry counts the rest."""

    return data | {
        "items": _bounded(
            cast("list[dict[str, Any]]", data["items"]),
            MAX_ITEM_PLACES,
        ),
        "others": _bounded(
            cast("list[dict[str, Any]]", data["others"]),
            MAX_OTHER_PLACES,
        ),
    }


def _bounded(
    entries: list[dict[str, Any]],
    room: int,
) -> list[dict[str, Any]]:
    """One place for each entry as far as they go, then the rest in order."""

    counts = []

    for entry in entries:
        counts.append(min(1, len(entry["places"]), room))
        room -= counts[-1]

    for position, entry in enumerate(entries):
        extra = min(len(entry["places"]) - counts[position], room)
        counts[position] += extra
        room -= extra

    return [
        entry
        | {
            "places": entry["places"][:count],
            "more": entry["more"] + len(entry["places"]) - count,
        }
        for entry, count in zip(entries, counts, strict=True)
    ]
