"""latest_eval_runs reads the newest valid run of each kind, newest file first."""

import json
from pathlib import Path

import pytest

from app.system import eval_runs
from app.system.eval_runs import latest_eval_runs


def _write(directory: Path, name: str, kind: str, finished_at: str, summary: dict) -> None:
    (directory / name).write_text(
        json.dumps(
            {
                "kind": kind,
                "finished_at": finished_at,
                "set": None,
                "model": None,
                "summary": summary,
            }
        ),
        encoding="utf-8",
    )


@pytest.fixture
def opened(monkeypatch) -> list[str]:
    """The names of the files the reader parses, in order."""

    names: list[str] = []
    read_run = eval_runs._read_run

    def recording(path: Path):
        names.append(path.name)
        return read_run(path)

    monkeypatch.setattr(eval_runs, "_read_run", recording)
    return names


def test_reads_each_kind_newest_file_first_and_stops_at_a_valid_run(tmp_path, opened) -> None:
    _write(tmp_path, "retrieval-20261201T100000Z.json", "retrieval", "2026-12-01T10:00:00+00:00", {"hit_at_1": 0.5})
    _write(tmp_path, "retrieval-20261203T100000Z.json", "retrieval", "2026-12-03T10:00:00+00:00", {"hit_at_1": 0.7})
    (tmp_path / "retrieval-20261204T100000Z.json").write_text(
        '{"kind": "retrieval", "finished_at": "2026-12-04T10:00:00+00:00", '
        '"set": null, "model": null, "summary": {"hit_at_1": NaN}}',
        encoding="utf-8",
    )
    (tmp_path / "answers-20261205T100000Z.json").write_text('{"kind": "answers"', encoding="utf-8")
    _write(tmp_path, "answers-20261202T100000Z.json", "answers", "2026-12-02T10:00:00+00:00", {"coverage": 0.4})
    _write(tmp_path, "answers-20261130T100000Z.json", "answers", "2026-11-30T10:00:00+00:00", {"coverage": 0.1})

    runs = latest_eval_runs(tmp_path)

    assert [(run.kind, run.file) for run in runs] == [
        ("retrieval", "retrieval-20261203T100000Z.json"),
        ("answers", "answers-20261202T100000Z.json"),
    ]
    assert sorted(opened) == [
        "answers-20261202T100000Z.json",
        "answers-20261205T100000Z.json",
        "retrieval-20261203T100000Z.json",
        "retrieval-20261204T100000Z.json",
    ]


def test_skips_a_file_whose_name_and_content_disagree_on_the_kind(tmp_path, opened) -> None:
    _write(tmp_path, "review-20261205T100000Z.json", "answers", "2026-12-05T10:00:00+00:00", {"coverage": 0.9})
    _write(tmp_path, "review-20261201T100000Z.json", "review", "2026-12-01T10:00:00+00:00", {"planted_recall": 1.0})

    runs = latest_eval_runs(tmp_path)

    assert [(run.kind, run.file) for run in runs] == [("review", "review-20261201T100000Z.json")]


def test_still_reads_files_saved_under_other_names_and_compares_finish_times(tmp_path, opened) -> None:
    _write(tmp_path, "retrieval-20261203T100000Z.json", "retrieval", "2026-12-03T10:00:00+00:00", {"hit_at_1": 0.7})
    _write(tmp_path, "mine.json", "retrieval", "2026-12-04T10:00:00+00:00", {"hit_at_1": 0.9})
    _write(tmp_path, "older.json", "answers", "2026-11-01T10:00:00+00:00", {"coverage": 0.2})

    runs = latest_eval_runs(tmp_path)

    assert [(run.kind, run.file) for run in runs] == [
        ("retrieval", "mine.json"),
        ("answers", "older.json"),
    ]
