"""The ``impact`` event of the review stream: its place, its data, its errors."""

import json
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient

from app.api.routes import review as review_route
from app.dependencies.providers import get_code_graph
from app.review import impact as impact_module
from tests.api.test_review_stream import (
    ONE_PROBLEM,
    _events,
    _model,
    _register,
    _stream,
    _use,
    client,  # noqa: F401  (the fixture)
    staged,  # noqa: F401  (the fixture)
)
from tests.review.conftest import git

TOOLS = "def count(text):\n    return len(text)\n\n\ndef other():\n    return 1\n"
CALLER = "from tools import count\n\nprint(count('a'))\n"


@pytest.fixture
def removed(repo: Path, stage: Any) -> Path:
    """A staged change that removes a function another file still uses."""

    stage({"tools.py": TOOLS, "caller.py": CALLER})
    git(repo, "commit", "-q", "-m", "first")
    stage({"tools.py": "def other():\n    return 1\n"})
    _register(repo)
    return repo


def _names(events: list[tuple[str, Any]]) -> list[str]:
    return [name for name, _ in events]


def test_a_removed_function_is_listed_with_the_place_that_uses_it(
    client: TestClient, removed: Path  # noqa: F811
) -> None:
    _use(lambda: _model([ONE_PROBLEM], ["VERDICT: CONFIRMED"]))

    events = _events(_stream(client, removed))

    assert _names(events)[:3] == ["checks", "impact", "progress"]
    item = events[1][1]["items"][0]
    assert (item["path"], item["name"], item["what"]) == ("tools.py", "count", "was removed")
    place = item["places"][0]
    assert (place["path"], place["line"], place["path_hidden"]) == ("caller.py", 1, False)
    assert "len(text)" not in json.dumps(events[1][1])


def test_a_pure_rename_has_its_impact_although_the_model_reads_nothing(
    client: TestClient, repo: Path, stage: Any  # noqa: F811
) -> None:
    stage({"tools.py": TOOLS, "caller.py": CALLER})
    git(repo, "commit", "-q", "-m", "first")
    git(repo, "mv", "tools.py", "helpers.py")
    _register(repo)
    asked = _use(lambda: _model([]))

    events = _events(_stream(client, repo))

    assert _names(events) == ["checks", "impact", "opinion"]
    assert asked == []
    places = [place["path"] for item in events[1][1]["items"] for place in item["places"]]
    assert "caller.py" in places


def test_a_crash_in_impact_leaves_the_checks_and_the_opinion(
    client: TestClient, staged: Path, monkeypatch: pytest.MonkeyPatch  # noqa: F811
) -> None:
    def crash(*args: Any, **kwargs: Any) -> Any:
        raise ValueError("quotes the staged code")

    monkeypatch.setattr(impact_module, "staged_impact", crash)
    _use(lambda: _model([ONE_PROBLEM], ["VERDICT: CONFIRMED"]))

    response = _stream(client, staged)
    events = _events(response)

    assert _names(events) == ["checks", "impact", "progress", "progress", "opinion"]
    assert events[1][1] == {"error": "the impact list did not work (ValueError)"}
    assert "quotes the staged code" not in response.text


def test_impact_does_not_run_with_a_secret_file_staged(
    client: TestClient, staged: Path, stage: Any, monkeypatch: pytest.MonkeyPatch  # noqa: F811
) -> None:
    stage({".env": "TOKEN=abcdefghijklmnopqrstuvwxyz\n"})
    search = MagicMock()
    monkeypatch.setattr(impact_module, "staged_impact", search)
    _use(lambda: _model([ONE_PROBLEM], ["VERDICT: CONFIRMED"]))

    events = _events(_stream(client, staged))

    assert events[1] == (
        "impact",
        {"error": "not run: a staged secret file already blocks this commit"},
    )
    assert _names(events)[-1] == "opinion"
    search.assert_not_called()


def test_a_client_that_leaves_after_the_impact_starts_no_model(
    removed: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    read = MagicMock()
    monkeypatch.setattr(review_route, "read_staged_change", read)
    model = MagicMock()
    events = review_route.review_events(removed, MagicMock(), model)

    assert next(events).startswith("event: checks")
    assert next(events).startswith("event: impact")
    events.close()

    read.assert_not_called()
    model.assert_not_called()


def test_a_place_says_when_masking_changed_its_path(
    client: TestClient, repo: Path, stage: Any  # noqa: F811
) -> None:
    token = "ghp_" + "a1B2c3D4e5F6g7H8i9J0k1L2"
    stage({"tools.py": TOOLS, f"{token}.py": CALLER})
    git(repo, "commit", "-q", "-m", "first")
    stage({"tools.py": "def other():\n    return 1\n"})
    _register(repo)
    _use(lambda: _model(["BEHAVIOUR\nNone\n\nPROBLEMS\nNO PROBLEMS"]))

    impact = dict(_events(_stream(client, repo)))["impact"]

    assert impact["items"][0]["places"][0]["path_hidden"] is True
    assert token not in json.dumps(impact)


def test_the_impact_shares_what_the_graph_service_has_read(
    client: TestClient, staged: Path, monkeypatch: pytest.MonkeyPatch  # noqa: F811
) -> None:
    given: list[Any] = []

    def spy(repo: Path, readings: Any = None) -> Any:
        given.append(readings)
        raise ValueError

    monkeypatch.setattr(impact_module, "staged_impact", spy)
    _use(lambda: _model([ONE_PROBLEM], ["VERDICT: CONFIRMED"]))

    _stream(client, staged)

    assert len(given) == 1
    assert given[0] is get_code_graph().readings
