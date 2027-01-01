"""Tests for building, keeping and renewing the graph of a project."""

import logging
import threading
import time
from collections.abc import Iterator
from typing import Any

import pytest

from app.dependencies import providers
from app.graph.service import CodeGraphService, _Build
from app.graph.snapshot import Readings, Snapshot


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
        # From this walk on, a walk gives one file and then waits.
        self.hang_from_walk: int | None = None
        self.go_on = threading.Event()
        self.unread: list[str] = []

    def texts(self) -> Iterator[tuple[str, str | None]]:
        self.walks += 1
        walk = self.walks

        if self.fail_from_walk is not None and self.walks >= self.fail_from_walk:
            raise OSError("secret name")

        for item in list(self.files.items()):
            if self.pause:
                time.sleep(self.pause)

            yield item

            if self.hang_from_walk is not None and walk >= self.hang_from_walk:
                self.go_on.wait(5)

        for path in self.unread:
            yield path, None


class NoList(list[str]):
    """Fails when it is read."""

    def __iter__(self) -> Iterator[str]:
        raise OSError("secret name")


def many(count: int = 10) -> dict[str, str]:
    return {f"m{number}.py": "def f(): ..." for number in range(count)}


def is_from_before(found: Snapshot, whole: Snapshot) -> bool:
    """Whether it is the earlier graph, and says that it is outdated."""

    return found.outdated and found._uses_of is whole._uses_of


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
    # The first walk went on in the background.
    assert files.walks == 1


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
    files = Files(many())
    files.hang_from_walk = 1
    service = CodeGraphService(seconds=0.1)

    with caplog.at_level(logging.WARNING):
        assert service.snapshot(files).missing > 0

        # What the walk meets when it goes on.
        files.unread = NoList()
        files.go_on.set()

        end = time.monotonic() + 5

        while not caplog.records and time.monotonic() < end:
            time.sleep(0.01)

    assert "OSError" in caplog.text
    assert "secret name" not in caplog.text

    files.unread = []

    assert until_complete(service, files).paths == set(files.files)


def test_a_failed_first_build_is_not_remembered() -> None:
    files = Files(many(1))
    files.fail_from_walk = 1
    service = CodeGraphService()

    with pytest.raises(OSError):
        service.snapshot(files)

    files.fail_from_walk = None

    assert service.snapshot(files).missing == 0


@pytest.fixture
def hanging() -> Iterator[Files]:
    files = Files(many(3))
    files.hang_from_walk = 1

    yield files

    # Let its threads end.
    files.go_on.set()


def test_a_source_that_hangs_does_not_hold_the_caller(hanging: Files) -> None:
    service = CodeGraphService(seconds=0.1)
    start = time.monotonic()

    first = service.snapshot(hanging)

    assert time.monotonic() - start < 0.5
    assert first.paths == {"m0.py"}
    assert first.missing > 0

    start = time.monotonic()

    assert service.snapshot(hanging) is first
    assert time.monotonic() - start < 0.05


def test_a_hanging_source_is_tried_again_but_not_for_ever(
    hanging: Files,
    caplog: pytest.LogCaptureFixture,
) -> None:
    service = CodeGraphService(seconds=0.02, give_up_seconds=0.03)

    with caplog.at_level(logging.WARNING):
        for _ in range(8):
            assert service.snapshot(hanging).missing > 0
            time.sleep(0.03)

    assert hanging.walks == 2
    assert "did not end" in caplog.text
    assert "m0" not in caplog.text

    hanging.hang_from_walk = None
    hanging.go_on.set()

    assert until_complete(service, hanging).paths == set(hanging.files)


def test_a_hanging_project_does_not_hold_up_another(hanging: Files) -> None:
    service = CodeGraphService(seconds=0.1)
    service.snapshot(hanging)

    assert service.snapshot(Files(many(2), key="other")).missing == 0


def test_a_source_that_starts_to_hang_leaves_the_whole_graph(
    hanging: Files,
) -> None:
    hanging.hang_from_walk = 2
    service = CodeGraphService(seconds=0.1, recheck_seconds=0)
    whole = service.snapshot(hanging)

    assert whole.missing == 0

    start = time.monotonic()

    assert is_from_before(service.snapshot(hanging), whole)
    assert time.monotonic() - start < 0.5


def test_a_whole_graph_is_never_replaced_by_a_part() -> None:
    files = Files(many())
    service = CodeGraphService(seconds=0.05, recheck_seconds=0)
    whole = service.snapshot(files)
    assert whole.missing == 0

    files.pause = 0.01
    files.files["new.py"] = "def f(): ..."
    seen = [service.snapshot(files)]

    while "new.py" not in seen[-1].paths and len(seen) < 100:
        time.sleep(0.01)
        seen.append(service.snapshot(files))

    assert "new.py" in seen[-1].paths
    assert all(item.missing == 0 for item in seen)
    assert is_from_before(seen[0], whole)


def test_a_slow_unchanged_source_keeps_its_whole_graph() -> None:
    files = Files(many())
    service = CodeGraphService(seconds=0.05, recheck_seconds=0)
    whole = service.snapshot(files)
    files.pause = 0.01

    for _ in range(10):
        found = service.snapshot(files)
        assert found is whole or is_from_before(found, whole)
        time.sleep(0.02)


def test_a_recheck_that_fails_keeps_the_whole_graph(
    caplog: pytest.LogCaptureFixture,
) -> None:
    files = Files(many(2))
    service = CodeGraphService(recheck_seconds=0)
    whole = service.snapshot(files)
    files.fail_from_walk = 2

    with caplog.at_level(logging.WARNING):
        old = service.snapshot(files)

    # It is still the graph from before, and says so.
    assert is_from_before(old, whole)
    assert "OSError" in caplog.text
    assert "secret name" not in caplog.text


def test_files_that_were_not_read_are_named() -> None:
    files = Files({"a.py": "import big"})
    files.unread = ["big.py"]
    service = CodeGraphService(recheck_seconds=0)
    first = service.snapshot(files)

    assert first.not_read == ("big.py",)
    assert first.missing == 0
    assert first.not_followed == ()

    files.unread = []

    assert service.snapshot(files).not_read == ()


def test_a_source_that_stops_early_is_not_read_again_and_again() -> None:
    files = Files(many(2))
    files.unread = [""]
    service = CodeGraphService(recheck_seconds=60)
    first = service.snapshot(files)

    assert first.missing == 1
    assert first.not_read == ()
    assert service.snapshot(files) is first
    assert files.walks == 1


def test_a_project_in_use_is_not_forgotten() -> None:
    slow = Files(many(5), pause=0.02)
    service = CodeGraphService(keep=1, recheck_seconds=60)
    results: list[Snapshot] = []
    threads = [
        threading.Thread(target=lambda: results.append(service.snapshot(slow)))
        for _ in range(2)
    ]

    for number, thread in enumerate(threads):
        thread.start()
        time.sleep(0.01)
        service.snapshot(Files(many(1), key=f"other{number}"))

    for thread in threads:
        thread.join()

    assert slow.walks == 1
    assert results[0] is results[1]


def test_a_model_change_keeps_the_graphs(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    before = providers.get_code_graph()

    monkeypatch.setattr(providers, "_seen_config_stamp", object())
    providers.refresh_model_configuration_if_changed()

    assert providers.get_code_graph() is before


def test_reading_is_true_for_a_part_and_false_for_the_whole_graph() -> None:
    files = Files(many(), pause=0.02)
    service = CodeGraphService(seconds=0.1)

    assert service.snapshot(files).reading
    assert not until_complete(service, files).reading


def test_a_project_over_the_file_limit_is_not_being_read_any_more() -> None:
    files = Files(many(2))
    files.unread = [""]
    found = CodeGraphService().snapshot(files)

    assert found.missing == 1
    assert not found.reading


def test_a_read_that_fails_every_time_does_not_say_that_it_goes_on() -> None:
    files = Files(many(4), pause=0.03)
    files.unread = NoList()
    service = CodeGraphService(seconds=0.05)
    seen = [service.snapshot(files)]

    assert seen[0].reading

    # What a client does that asks again for as long as ``reading`` is true.
    while seen[-1].reading and len(seen) < 100:
        time.sleep(0.01)
        seen.append(service.snapshot(files))

    assert not seen[-1].reading
    assert seen[-1].missing > 0

    # Later reads of it are no promise either.
    for _ in range(20):
        assert not service.snapshot(files).reading
        time.sleep(0.01)

    files.unread = []

    assert until_complete(service, files).paths == set(files.files)


def test_a_read_that_was_given_up_does_not_say_that_it_goes_on(
    hanging: Files,
) -> None:
    service = CodeGraphService(seconds=0.02, give_up_seconds=0.03)

    assert service.snapshot(hanging).reading

    for _ in range(6):
        time.sleep(0.03)
        assert not service.snapshot(hanging).reading


def test_a_project_that_no_thread_is_left_for_is_not_being_read(
    monkeypatch: pytest.MonkeyPatch,
    hanging: Files,
) -> None:
    monkeypatch.setattr("app.graph.service._MOST_THREADS", 1)
    service = CodeGraphService(seconds=0.02)
    service.snapshot(hanging)

    other = service.snapshot(Files(many(1), key="other"))

    assert other.missing == 1
    assert not other.reading


def test_a_hanging_read_that_cannot_be_tried_again_does_not_go_on_either(
    monkeypatch: pytest.MonkeyPatch,
    hanging: Files,
) -> None:
    monkeypatch.setattr("app.graph.service._MOST_THREADS", 1)
    service = CodeGraphService(seconds=0.02, give_up_seconds=0.05)

    assert service.snapshot(hanging).reading

    time.sleep(0.06)

    assert not service.snapshot(hanging).reading
    assert hanging.walks == 1


@pytest.fixture
def slow_parser(monkeypatch: pytest.MonkeyPatch) -> None:
    read = Readings.read

    def slowly(self: Readings, *args: Any) -> Any:
        if self.get(*args[:2]) is None:
            time.sleep(0.03)

        return read(self, *args)

    monkeypatch.setattr(Readings, "read", slowly)


def test_a_slow_source_that_moves_on_is_not_given_up() -> None:
    files = Files(many(), pause=0.05)
    service = CodeGraphService(seconds=0.02, give_up_seconds=0.2)
    seen = [service.snapshot(files)]
    end = time.monotonic() + 5

    while seen[-1].missing and time.monotonic() < end:
        assert seen[-1].reading
        time.sleep(0.02)
        seen.append(service.snapshot(files))

    assert seen[-1].paths == set(files.files)
    assert files.walks == 1


def test_parsing_for_long_is_no_reason_to_give_up(slow_parser: None) -> None:
    files = Files(many())
    service = CodeGraphService(seconds=0.02, give_up_seconds=0.1)
    seen = [service.snapshot(files)]
    end = time.monotonic() + 5

    while seen[-1].missing and time.monotonic() < end:
        assert seen[-1].reading
        time.sleep(0.02)
        seen.append(service.snapshot(files))

    assert not seen[-1].missing
    assert files.walks == 1


def test_a_part_grows_while_the_rest_is_read(slow_parser: None) -> None:
    files = Files(
        {"a.py": "def f(): ...", **{f"b{n:02}.py": "from a import f" for n in range(30)}},
    )
    service = CodeGraphService(seconds=0.1)
    parts = [service.snapshot(files)]
    end = time.monotonic() + 5

    while parts[-1].missing and time.monotonic() < end:
        time.sleep(0.02)
        parts.append(service.snapshot(files))

    missing = [part.missing for part in parts]
    uses = [len(part.uses_of(("a.py", "f"))) for part in parts]

    assert len(set(missing)) > 4
    assert missing == sorted(missing, reverse=True)
    assert uses == sorted(uses)
    assert uses[-1] == 30
    # Asking is what shows a part, not what makes it.
    assert files.walks == 1


def test_nobody_waits_long_for_a_newer_graph_when_there_is_one() -> None:
    files = Files(many(5))
    service = CodeGraphService(recheck_seconds=0, newer_seconds=0.05)
    whole = service.snapshot(files)
    files.pause = 0.1
    files.files["new.py"] = "def g(): ..."
    asked = time.perf_counter()
    old = service.snapshot(files)

    assert time.perf_counter() - asked < 0.3
    assert is_from_before(old, whole)

    # Who must know waits for it, and a reading since then is new enough.
    new = service.snapshot(files, since=asked)
    assert "new.py" in new.paths
    assert not new.outdated
    assert service.snapshot(files, since=asked) is new
    assert files.walks == 2


def edit_behind_a_running_walk(service: CodeGraphService, files: Files) -> None:
    """a.py changes after the second walk has read it."""

    service.snapshot(files)
    files.hang_from_walk = 2
    files.go_on.clear()
    assert service.snapshot(files).outdated
    assert files.walks == 2
    files.hang_from_walk = None
    files.files["a.py"] = "def g(): ..."


def test_a_reading_from_before_the_edit_is_not_enough() -> None:
    files = Files({"a.py": "def f(): ...", "b.py": ""})
    service = CodeGraphService(recheck_seconds=0, newer_seconds=0.05)
    edit_behind_a_running_walk(service, files)
    asked = time.perf_counter()
    threading.Timer(0.1, files.go_on.set).start()

    new = service.snapshot(files, since=asked)

    syntax = new.syntax("a.py")
    assert syntax is not None
    assert [item.qualified_name for item in syntax.definitions] == ["g"]
    assert not new.outdated
    assert files.walks == 3


def test_a_graph_that_is_ready_while_a_part_is_made_is_checked_too(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    files = Files({"a.py": "def f(): ..."})
    files.hang_from_walk = 1
    service = CodeGraphService(seconds=0.1)
    make_part = _Build.make_part

    def slowly(build: _Build, readings: Readings, deadline: float) -> None:
        make_part(build, readings, deadline)
        files.go_on.set()
        assert build.done.wait(5)

    monkeypatch.setattr(_Build, "make_part", slowly)
    # Started for another caller, this reading has a.py before the edit.
    build = service._build(service._project(files.key), files)
    assert build is not None

    while not build.texts:
        time.sleep(0.001)

    files.files["a.py"] = "def g(): ..."
    found = service.snapshot(files, since=time.perf_counter())

    assert found.missing == 0
    assert found.outdated
    assert files.walks == 1


def test_both_readings_have_one_time_limit_together() -> None:
    files = Files({"a.py": "def f(): ..."})
    service = CodeGraphService(seconds=0.5, recheck_seconds=0, newer_seconds=0.05)
    edit_behind_a_running_walk(service, files)
    files.pause = 0.8
    asked = time.perf_counter()
    threading.Timer(0.2, files.go_on.set).start()

    old = service.snapshot(files, since=asked)

    assert old.outdated
    assert time.perf_counter() - asked < 0.75
    assert files.walks == 3


def test_a_reading_that_fails_after_the_question_is_not_tried_for_ever() -> None:
    files = Files(many(2))
    service = CodeGraphService(recheck_seconds=60)
    service.snapshot(files)
    files.fail_from_walk = 2

    assert service.snapshot(files, since=time.perf_counter()).outdated
    assert files.walks == 2
    # Also while the files are not looked at again.
    assert service.snapshot(files).outdated

    files.fail_from_walk = None
    assert not service.snapshot(files, since=time.perf_counter()).outdated
