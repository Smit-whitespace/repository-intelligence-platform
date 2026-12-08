"""GET /api/v1/system/eval-runs serves the latest saved eval run per kind."""

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.api.routes import system
from app.main import create_application

URL = "/api/v1/system/eval-runs"


def _write(directory: Path, name: str, kind: str, finished_at: str, summary: dict) -> None:
    (directory / name).write_text(
        json.dumps(
            {
                "kind": kind,
                "finished_at": finished_at,
                "set": "tuning",
                "model": None,
                "summary": summary,
            }
        ),
        encoding="utf-8",
    )


@pytest.fixture
def runs_dir(tmp_path, monkeypatch) -> Path:
    monkeypatch.setattr(system, "EVAL_RUNS_DIR", tmp_path)
    return tmp_path


def _valid(directory: Path) -> None:
    _write(directory, "retrieval-1.json", "retrieval", "2026-12-01T10:00:00+00:00", {"hit_at_1": 0.5})
    _write(directory, "retrieval-2.json", "retrieval", "2026-12-02T10:00:00+00:00", {"hit_at_1": 0.7})
    _write(directory, "answers-1.json", "answers", "2026-12-02T11:00:00+00:00", {"coverage": 0.4})


def test_latest_run_per_kind_wins(runs_dir) -> None:
    _valid(runs_dir)

    body = TestClient(create_application()).get(URL).json()

    assert [run["kind"] for run in body["runs"]] == ["retrieval", "answers"]
    assert body["runs"][0]["summary"]["hit_at_1"] == 0.7
    assert body["runs"][0]["file"] == "retrieval-2.json"
    assert body["directory"] == str(runs_dir)


def test_malformed_files_are_skipped(runs_dir) -> None:
    _valid(runs_dir)
    expected = TestClient(create_application()).get(URL).json()["runs"]

    (runs_dir / "broken.json").write_text('{"kind": "retrieval"', encoding="utf-8")
    (runs_dir / "list.json").write_text("[]", encoding="utf-8")
    _write(runs_dir, "unknown.json", "other", "2026-12-05T10:00:00+00:00", {"x": 1})
    _write(runs_dir, "text.json", "retrieval", "2026-12-05T10:00:00+00:00", {"hit_at_1": "high"})
    _write(runs_dir, "bool.json", "answers", "2026-12-05T10:00:00+00:00", {"coverage": True})

    for name, literal in (
        ("nan.json", "NaN"),
        ("inf.json", "Infinity"),
        ("neginf.json", "-Infinity"),
        ("huge.json", "1" + "0" * 400),
    ):
        (runs_dir / name).write_text(
            '{"kind": "review", "finished_at": "2026-12-05T10:00:00+00:00", '
            '"set": null, "model": null, "summary": {"x": ' + literal + "}}",
            encoding="utf-8",
        )

    response = TestClient(create_application()).get(URL)

    assert response.status_code == 200
    assert response.json()["runs"] == expected


def test_missing_directory_returns_no_runs(tmp_path, monkeypatch) -> None:
    missing = tmp_path / "absent"
    monkeypatch.setattr(system, "EVAL_RUNS_DIR", missing)

    response = TestClient(create_application()).get(URL)

    assert response.status_code == 200
    assert response.json() == {"runs": [], "directory": str(missing)}


def test_eval_runs_needs_token() -> None:
    client = TestClient(create_application())
    client.headers.pop("Authorization")

    assert client.get(URL).status_code == 401


def test_citations_kind_comes_last(runs_dir) -> None:
    _valid(runs_dir)
    _write(
        runs_dir,
        "citations-20261203T090507Z.json",
        "citations",
        "2026-12-03T09:05:07+00:00",
        {"unsupported": 0.2, "labelled": 50, "owner_checked": 15, "owner_disagreed": 2},
    )
    _write(runs_dir, "review-1.json", "review", "2026-12-02T12:00:00+00:00", {"planted_recall": 1})

    body = TestClient(create_application()).get(URL).json()

    assert [run["kind"] for run in body["runs"]] == [
        "retrieval",
        "answers",
        "review",
        "citations",
    ]
    assert body["runs"][-1]["summary"]["unsupported"] == 0.2
    assert body["runs"][-1]["file"] == "citations-20261203T090507Z.json"
