"""An agent gets a bounded impact list; what is left out is counted."""

from typing import Any

from app.mcp_server.impact import bounded_impact


def _entry(name: str, places: int, more: int = 0) -> dict[str, Any]:
    return {
        "name": name,
        "places": [{"path": f"{name}.py", "line": line} for line in range(places)],
        "more": more,
    }


def _shape(entries: list[dict[str, Any]]) -> list[tuple[str, int, int]]:
    return [(entry["name"], len(entry["places"]), entry["more"]) for entry in entries]


def test_a_list_within_the_limits_is_as_it_was() -> None:
    data = {"items": [_entry("a", 200)], "others": [_entry("b", 100, 2)], "missing": 3}

    assert bounded_impact(data) == data


def test_each_entry_gets_a_place_before_one_gets_more() -> None:
    data = {
        "items": [_entry("a", 300, 1), _entry("b", 2), _entry("c", 5)],
        "others": [_entry("d", 101)],
    }

    found: Any = bounded_impact(data)

    assert _shape(found["items"]) == [("a", 198, 103), ("b", 1, 1), ("c", 1, 4)]
    assert _shape(found["others"]) == [("d", 100, 1)]
    # The data that came in is left alone.
    assert len(data["items"][0]["places"]) == 300


def test_an_entry_without_room_keeps_its_name_and_its_count() -> None:
    found: Any = bounded_impact({"items": [], "others": [_entry(str(n), 2) for n in range(101)]})

    assert _shape(found["others"])[99:] == [("99", 1, 1), ("100", 0, 2)]
