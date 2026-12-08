"""Where eval runs are saved and what a saved run looks like."""

from datetime import UTC, datetime

from eval.runs import default_run_path, run_record

NOW = datetime(2026, 12, 3, 9, 5, 7, tzinfo=UTC)


def test_default_run_path_names_kind_and_utc_time(tmp_path) -> None:
    directory = tmp_path / "r"

    path = default_run_path("retrieval", now=NOW, directory=directory)

    assert path == directory / "retrieval-20261203T090507Z.json"
    assert directory.is_dir()


def test_run_paths_never_collide(tmp_path) -> None:
    first = default_run_path("answers", now=NOW, directory=tmp_path)
    first.write_text("{}")

    second = default_run_path("answers", now=NOW, directory=tmp_path)

    assert first.name == "answers-20261203T090507Z.json"
    assert second == tmp_path / "answers-20261203T090508Z.json"

    second.write_text("{}")

    assert default_run_path("answers", now=NOW, directory=tmp_path).name == (
        "answers-20261203T090509Z.json"
    )


def test_run_record_shape() -> None:
    record = run_record("answers", {"coverage": 0.5}, set_name="tuning", model="a/b", now=NOW)

    assert set(record) == {"kind", "finished_at", "set", "model", "summary"}
    assert record["finished_at"] == "2026-12-03T09:05:07+00:00"
    assert record["summary"] == {"coverage": 0.5}
