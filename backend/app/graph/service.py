"""Build, keep and renew the graphs of the projects that are open.

For the app and MCP, where the same project is asked about many times.
Files come from a ``SourceFiles``, which decides what may be read. It
may be slow or never end, so it is only ever read in a background
thread, and a request waits for that thread for a limited time.
"""

import logging
import threading
import time
from collections import OrderedDict
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field, replace
from typing import Protocol

from app.graph.snapshot import (
    LANGUAGES,
    Readings,
    Snapshot,
    build_snapshot,
    text_hash,
)

logger = logging.getLogger(__name__)

# Of the time limit: the rest is for making a part out of what is there.
_SHARE_FOR_WAITING = 0.7

# A part is made again after this many times as long as making it took, so
# that the whole graph is not much later for it.
_RENEW_AFTER = 5

_SUFFIXES = tuple(
    suffix for language in LANGUAGES for suffix in language.suffixes
)

# Threads that may run at once. Only a source that hangs gets this far.
_MOST_THREADS = 8
_MOST_THREADS_PER_PROJECT = 2


class SourceFiles(Protocol):
    """The files of one project, as ``RepositoryWorkspace`` gives them."""

    @property
    def key(self) -> str:
        """The same for the same project, however it was opened."""

    def texts(self) -> Iterator[tuple[str, str | None]]:
        """Path and text of every source file, as they are now.

        The text is None for a file that could not be read. A last
        ``("", None)`` says that there are more files than these.
        """


@dataclass(eq=False)
class _Build:
    """One reading of a project's files, in a thread of its own."""

    start: float
    # The same moment by the finer clock, on which an edit, a question and a
    # reading in quick succession do not fall together.
    began: float = field(default_factory=time.perf_counter)
    # Filled by the thread, and read by requests that can't wait longer.
    texts: dict[str, str] = field(default_factory=dict)
    not_read: list[str] = field(default_factory=list)
    has_more: bool = False
    is_collected: bool = False
    # When the source last gave a file.
    moved: float = 0.0

    done: threading.Event = field(default_factory=threading.Event)
    error: Exception | None = None

    # The graph of what there is so far. A request makes the first one at
    # the time limit, and after that only the thread makes newer ones.
    part: Snapshot | None = None
    part_lock: threading.Lock = field(default_factory=threading.Lock)
    part_made: float = 0.0
    part_took: float = 0.0

    def hangs(
        self,
        seconds: float,
    ) -> bool:
        """Whether the source gave nothing for so long.

        With all texts there, the rest is work that ends, however long it
        takes.
        """

        return (
            not self.is_collected
            and time.monotonic() - max(self.start, self.moved) >= seconds
        )

    def make_part(
        self,
        readings: Readings,
        deadline: float,
    ) -> None:
        """The first part: reads what it can in the time there is."""

        began = time.monotonic()
        self._keep_part(self.snapshot(readings, deadline), began)

    def renew_part(
        self,
        readings: Readings,
    ) -> None:
        """A newer part of the files read by now, if one was asked for."""

        began = time.monotonic()

        if (
            self.part is None
            or began - self.part_made < self.part_took * _RENEW_AFTER
        ):
            return

        unread = {
            path
            for path, text in self.texts.items()
            if path.lower().endswith(_SUFFIXES)
            and readings.get(path, text) is None
        }
        found = build_snapshot(
            {
                path: text
                for path, text in self.texts.items()
                if path not in unread
            },
            readings,
            extra_paths=unread,
            not_read=list(self.not_read),
        )
        missing = len(unread) + self.has_more
        self._keep_part(replace(found, missing=found.missing + missing), began)

    def _keep_part(
        self,
        part: Snapshot,
        began: float,
    ) -> None:
        self.part_made = time.monotonic()
        self.part_took = self.part_made - began
        self.part = replace(part, reading=True)

    def snapshot(
        self,
        readings: Readings,
        deadline: float | None = None,
        on_read: Callable[[], None] | None = None,
    ) -> Snapshot:
        """The graph of the files so far."""

        # Asked first: the thread may add files in the meantime.
        is_all = self.is_collected and not self.has_more
        found = build_snapshot(
            dict(self.texts),
            readings,
            not_read=list(self.not_read),
            deadline=deadline,
            on_read=on_read,
        )

        if is_all:
            return found

        # How many more there are is not known: at least one.
        return replace(found, missing=found.missing + 1)

    def contents(
        self,
    ) -> tuple[object, ...]:
        """Equal if nothing changed between two readings."""

        return (
            {path: text_hash(text) for path, text in self.texts.items()},
            sorted(self.not_read),
            self.has_more,
        )


@dataclass(eq=False)
class _Project:
    """What is kept of a project. Changed under the service's lock."""

    # The graph of all files, which only a newer one of all replaces.
    whole: Snapshot | None = None
    contents: tuple[object, ...] = ()
    # When its files were last found unchanged, and when that reading began
    # (by ``perf_counter``).
    checked: float = 0.0
    read_from: float = 0.0

    build: _Build | None = None
    threads: int = 0

    # A reading failed or was given up, and none has succeeded since. The
    # next may do no better, so nobody is told to wait for it.
    has_failed: bool = False


class CodeGraphService:
    """One graph per project, built once and shared by every caller."""

    def __init__(
        self,
        seconds: float = 15.0,
        keep: int = 4,
        recheck_seconds: float = 2.0,
        give_up_seconds: float = 120.0,
        newer_seconds: float = 5.0,
    ) -> None:
        self._seconds = seconds
        self._keep = keep
        self._recheck_seconds = recheck_seconds
        self._give_up_seconds = give_up_seconds
        self._newer_seconds = min(newer_seconds, seconds)
        self._readings = Readings()
        # Held for moments only, never while files are read.
        self._lock = threading.Lock()
        self._projects: OrderedDict[str, _Project] = OrderedDict()
        self._threads = 0

    @property
    def readings(
        self,
    ) -> Readings:
        """What was read of each text, for others that read the same files."""

        return self._readings

    def snapshot(
        self,
        files: SourceFiles,
        *,
        since: float | None = None,
    ) -> Snapshot:
        """The graph of a project, if need be after reading its files again.

        A whole graph is used for ``recheck_seconds``. After that the files
        are read again, and if that takes longer than ``newer_seconds`` the
        last whole graph is given, with ``outdated`` set. ``since`` is a
        ``time.perf_counter()``: only a reading that began after it is new
        enough, and it is waited for until the time limit, counted from
        ``since``.

        If there is no whole graph yet, ``missing`` is not 0, and
        ``reading`` says whether to ask again. It is False for a project
        with more files than can be read, and after a reading that failed
        or hung, until one succeeds.
        """

        until = time.monotonic() + (
            self._newer_seconds
            if since is None
            else self._seconds - (time.perf_counter() - since)
        )

        while True:
            with self._lock:
                project = self._project(files.key)
                kept = self._kept(project, since)

                if kept is not None:
                    return kept

                has_whole = project.whole is not None
                build = self._build(project, files)

            if build is None:
                return self._last(project, None) or _nothing_yet()

            first = build.start + self._seconds * _SHARE_FOR_WAITING
            limit = until if has_whole else first
            build.done.wait(max(0.0, limit - time.monotonic()))

            # It may have read a file before the caller changed it.
            if (
                since is None
                or build.began >= since
                or project.whole is None
                or not build.done.is_set()
                or time.monotonic() >= until
            ):
                break

        # A whole graph that is ready by now is better than a part.
        oldest = build.began if since is None else since

        return self._last(project, oldest) or self._part(project, build, oldest)

    def _kept(
        self,
        project: _Project,
        since: float | None,
    ) -> Snapshot | None:
        """The whole graph, if it is new enough. Called under the lock."""

        whole = project.whole

        if whole is None:
            return None

        if since is not None:
            return whole if project.read_from >= since else None

        if time.monotonic() - project.checked >= self._recheck_seconds:
            return None

        return replace(whole, outdated=True) if project.has_failed else whole

    def _last(
        self,
        project: _Project,
        since: float | None,
    ) -> Snapshot | None:
        """The whole graph there is; outdated unless it was read since then."""

        with self._lock:
            whole = project.whole

            if whole is None or (
                since is not None and project.read_from >= since
            ):
                return whole

            return replace(whole, outdated=True)

    def _project(
        self,
        key: str,
    ) -> _Project:
        project = self._projects.setdefault(key, _Project())
        self._projects.move_to_end(key)

        # The least recently used go first, but never one that is being
        # built: the next request would start a second build.
        idle = [
            name
            for name, item in self._projects.items()
            if item is not project and not item.threads
        ]

        for name in idle[: max(0, len(self._projects) - self._keep)]:
            del self._projects[name]

        return project

    def _build(
        self,
        project: _Project,
        files: SourceFiles,
    ) -> _Build | None:
        """The build that runs, or a new one. None if too many hang."""

        now = time.monotonic()
        current = project.build

        if current is not None:
            if not current.hangs(self._give_up_seconds):
                return current

            project.has_failed = True

            if project.threads >= _MOST_THREADS_PER_PROJECT:
                return current

        if self._threads >= _MOST_THREADS:
            return current

        if current is not None:
            logger.warning(
                "Reading the files of a code graph did not end: no new file "
                "in %d seconds; trying again.",
                self._give_up_seconds,
            )

        build = _Build(now)
        threading.Thread(
            target=self._run,
            args=(project, build, files),
            name="code-graph",
            # It may hang, and must not keep the program from ending.
            daemon=True,
        ).start()
        project.build = build
        project.threads += 1
        self._threads += 1

        return build

    def _part(
        self,
        project: _Project,
        build: _Build,
        since: float,
    ) -> Snapshot:
        """What can be said of a project before all of it is read."""

        if build.error is not None and build.part is None:
            raise build.error

        if build.part is None:
            with build.part_lock:
                if build.part is None:
                    build.make_part(
                        self._readings,
                        deadline=build.start + self._seconds,
                    )

        part = build.part
        # It may be ready by now, and from before the question.
        last = self._last(project, since)

        if last is not None or part is None:
            return last or _nothing_yet()

        reading = not (build.done.is_set() or project.has_failed)

        return (
            part
            if part.reading == reading
            else replace(part, reading=reading)
        )

    def _run(
        self,
        project: _Project,
        build: _Build,
        files: SourceFiles,
    ) -> None:
        """Build the whole graph, however long that takes."""

        try:
            for path, text in files.texts():
                build.moved = time.monotonic()

                if text is not None:
                    build.texts[path] = text

                elif path:
                    build.not_read.append(path)

                else:
                    build.has_more = True

            build.is_collected = True
            self._finish(project, build)

        except Exception as error:
            # The message may hold a path or code, so only the type.
            logger.warning(
                "Reading the files of a code graph failed: %s",
                type(error).__name__,
            )
            build.error = error

            with self._lock:
                # The graph there is stays, and is not checked at once.
                project.checked = time.monotonic()
                project.has_failed = True

        finally:
            with self._lock:
                self._threads -= 1
                project.threads -= 1

                if project.build is build:
                    project.build = None

            build.done.set()

    def _finish(
        self,
        project: _Project,
        build: _Build,
    ) -> None:
        contents = build.contents()

        with self._lock:
            whole = project.whole if project.contents == contents else None

        if whole is None:
            whole = build.snapshot(
                self._readings,
                on_read=lambda: build.renew_part(self._readings),
            )

        with self._lock:
            # An older reading may end after a newer one.
            if build.began >= project.read_from:
                project.whole = whole
                project.has_failed = False
                project.contents = contents
                project.read_from = build.began
                project.checked = time.monotonic()


def _nothing_yet() -> Snapshot:
    """The graph of a project whose files could not even be asked for.

    ``reading`` is False: no thread is at work on it, and those of other
    projects may hang for good.
    """

    return replace(
        build_snapshot({}, Readings()),
        missing=1,
    )
