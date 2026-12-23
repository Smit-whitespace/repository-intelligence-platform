"""Tests for building, keeping and renewing the graph of a project."""

import logging
import threading
import time
from collections.abc import Iterator

import pytest

from app.dependencies import providers
from app.graph.service import CodeGraphService
from app.graph.snapshot import Snapshot


class Files:
    """A made-up project that counts how often it is walked."""

    def __init__(
        self,
        texts: dict[str, str],
        key: str = "project",
        pause: float = 0.0,
    ) -> None:
        self.key = key
        self.files = texts
        self.pause = pause
        self.walks = 0
        self.fail_from_walk: int | None = None

    def texts(self) -> Iterator[tuple[str, str]]:
        self.walks += 1

        if self.fail_from_walk is not None and self.walks >= self.fail_from_walk:
            raise OSError("secret name")

        for item in list(self.files.items()):
            time.sleep(self.pause)

            yield item


def many(count: int = 10) -> dict[str, str]:
    return {f"m{number}.py": "def f(): ..." for number in range(count)}


def until_complete(service: CodeGraphService, files: Files) -> Snapshot:
    end = time.monotonic() + 5

    while time.monotonic() < end:
        snapshot = service.snapshot(files)

        if not snapshot.missing:
            return snapshot

        time.sleep(0.01)

    raise AssertionError("the graph was never complete")


def test_a_slow_project_gives_a_part_and_then_everything() -> None:
    files = Files(many(), pause=0.02)
    service = CodeGraphService(seconds=0.1)

    first = service.snapshot(files)

    assert first.missing > 0
    assert len(first.paths) < 10
    # While the rest is read, the part is there at once.
    assert service.snapshot(files) is first

    full = until_complete(service, files)

    assert full.paths == set(files.files)
    assert files.walks == 2


def test_a_finished_graph_is_used_again_without_a_walk() -> None:
    files = Files(many(2))
    service = CodeGraphService(recheck_seconds=60)

    assert service.snapshot(files) is service.snapshot(files)
    assert files.walks == 1


def test_unchanged_files_keep_the_graph_after_the_recheck() -> None:
    files = Files(many(2))
    service = CodeGraphService(recheck_seconds=0)

    assert service.snapshot(files) is service.snapshot(files)
    assert files.walks == 2


def test_changed_new_and_deleted_files_are_seen_after_the_recheck() -> None:
    files = Files({"a.py": "def f(): ...", "b.py": "from a import f"})
    service = CodeGraphService(recheck_seconds=0)
    first = service.snapshot(files)

    assert len(first.uses_of(("a.py", "f"))) == 1

    files.files["b.py"] = "from a import f\nf()"

    assert len(service.snapshot(files).uses_of(("a.py", "f"))) == 2

    files.files["c.py"] = "from a import f"

    assert len(service.snapshot(files).uses_of(("a.py", "f"))) == 3

    del files.files["b.py"]
    last = service.snapshot(files)

    assert last.paths == {"a.py", "c.py"}
    assert len(last.uses_of(("a.py", "f"))) == 1
    # What was handed out before stays as it was.
    assert len(first.uses_of(("a.py", "f"))) == 1


def test_two_threads_cause_one_build() -> None:
    files = Files(many(5), pause=0.01)
    service = CodeGraphService(recheck_seconds=60)
    results: list[Snapshot] = []
    threads = [
        threading.Thread(target=lambda: results.append(service.snapshot(files)))
        for _ in range(4)
    ]

    for thread in threads:
        thread.start()

    for thread in threads:
        thread.join()

    assert len(results) == 4
    assert all(item is results[0] for item in results)
    assert files.walks == 1


def test_the_fifth_project_replaces_the_one_unused_longest() -> None:
    projects = [Files(many(1), key=str(number)) for number in range(5)]
    service = CodeGraphService(recheck_seconds=60)

    for files in projects[:4]:
        service.snapshot(files)

    service.snapshot(projects[0])
    service.snapshot(projects[4])

    for files in projects:
        if files is not projects[1]:
            service.snapshot(files)

    assert [files.walks for files in projects] == [1, 1, 1, 1, 1]

    service.snapshot(projects[1])

    assert projects[1].walks == 2


def test_a_failed_background_build_is_logged_and_tried_again(
    caplog: pytest.LogCaptureFixture,
) -> None:
    files = Files(many(), pause=0.02)
    files.fail_from_walk = 2
    service = CodeGraphService(seconds=0.1)

    with caplog.at_level(logging.WARNING):
        assert service.snapshot(files).missing > 0

        end = time.monotonic() + 5

        while not caplog.records and time.monotonic() < end:
            time.sleep(0.01)

    assert "OSError" in caplog.text
    assert "secret name" not in caplog.text

    files.fail_from_walk = None

    assert until_complete(service, files).paths == set(files.files)


def test_a_failed_first_build_is_not_remembered() -> None:
    files = Files(many(1))
    files.fail_from_walk = 1
    service = CodeGraphService()

    with pytest.raises(OSError):
        service.snapshot(files)

    files.fail_from_walk = None

    assert service.snapshot(files).missing == 0


def test_a_model_change_keeps_the_graphs(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    before = providers.get_code_graph()

    monkeypatch.setattr(providers, "_seen_config_stamp", object())
    providers.refresh_model_configuration_if_changed()

    assert providers.get_code_graph() is before
