"""Build, keep and renew the graphs of the projects that are open.

For the app and MCP, where the same project is asked about many times.
Files come from a ``SourceFiles``, which decides what may be read.
"""

import logging
import threading
import time
from collections import OrderedDict
from collections.abc import Iterator
from dataclasses import dataclass, field, replace
from typing import Protocol

from app.graph.snapshot import (
    Readings,
    Snapshot,
    build_snapshot,
    text_hash,
)

logger = logging.getLogger(__name__)

# Of the time limit: the rest is for reading what was collected.
_SHARE_FOR_COLLECTING = 0.5


class SourceFiles(Protocol):
    """The files of one project, as ``RepositoryWorkspace`` gives them."""

    @property
    def key(self) -> str:
        """The same for the same project, however it was opened."""

    def texts(self) -> Iterator[tuple[str, str]]:
        """Path and text of every source file, as they are now."""


@dataclass(eq=False)
class _Project:
    # Held while a request builds, so others wait for its result.
    lock: threading.Lock = field(default_factory=threading.Lock)
    snapshot: Snapshot | None = None
    # The texts the snapshot was built from: path -> hash.
    texts: dict[str, bytes] = field(default_factory=dict)
    checked: float = 0.0
    # A background thread is reading what the time limit left out.
    finishing: bool = False


class CodeGraphService:
    """One graph per project, built once and shared by every caller."""

    def __init__(
        self,
        seconds: float = 15.0,
        keep: int = 4,
        recheck_seconds: float = 2.0,
    ) -> None:
        self._seconds = seconds
        self._keep = keep
        self._recheck_seconds = recheck_seconds
        self._readings = Readings()
        self._lock = threading.Lock()
        self._projects: OrderedDict[str, _Project] = OrderedDict()

    def snapshot(
        self,
        files: SourceFiles,
    ) -> Snapshot:
        """The graph of a project as its files are now.

        A change is seen after at most ``recheck_seconds``. If ``missing``
        is not 0, the time ran out: the rest is being read, and a later
        call gives the whole graph.
        """

        project = self._project(files.key)

        with project.lock:
            current = project.snapshot

            if current is not None and (
                project.finishing
                or (
                    not current.missing
                    and time.monotonic() - project.checked
                    < self._recheck_seconds
                )
            ):
                return current

            return self._renew(project, files)

    def _project(
        self,
        key: str,
    ) -> _Project:
        with self._lock:
            project = self._projects.setdefault(key, _Project())
            self._projects.move_to_end(key)

            # The least recently used go first, but never one that is
            # being built: the next request would start a second build.
            idle = [
                name
                for name, item in self._projects.items()
                if item is not project
                and not item.finishing
                and not item.lock.locked()
            ]

            for name in idle[: max(0, len(self._projects) - self._keep)]:
                del self._projects[name]

            return project

    def _renew(
        self,
        project: _Project,
        files: SourceFiles,
    ) -> Snapshot:
        """Build the graph again if a file changed. Needs the lock."""

        start = time.monotonic()
        texts, collected_all = _collect(
            files,
            start + self._seconds * _SHARE_FOR_COLLECTING,
        )
        hashes = {path: text_hash(text) for path, text in texts.items()}
        current = project.snapshot

        if (
            current is None
            or current.missing
            or not collected_all
            or hashes != project.texts
        ):
            current = build_snapshot(
                texts,
                self._readings,
                deadline=start + self._seconds,
            )

            if not collected_all:
                # How many more there are is not known: at least one.
                current = replace(current, missing=current.missing + 1)

        if current.missing:
            threading.Thread(
                target=self._finish,
                args=(project, files),
                name="code-graph",
                daemon=True,
            ).start()
            project.finishing = True

        self._keep_result(project, current, hashes)

        return current

    def _finish(
        self,
        project: _Project,
        files: SourceFiles,
    ) -> None:
        """Build the whole graph, however long that takes."""

        try:
            texts = dict(files.texts())
            snapshot = build_snapshot(texts, self._readings)
            hashes = {path: text_hash(text) for path, text in texts.items()}

        except Exception as error:
            # The message may hold a path or code, so only the type.
            logger.warning(
                "Reading the rest of a code graph failed: %s",
                type(error).__name__,
            )

            with project.lock:
                project.finishing = False

        else:
            with project.lock:
                self._keep_result(project, snapshot, hashes)
                project.finishing = False

    @staticmethod
    def _keep_result(
        project: _Project,
        snapshot: Snapshot,
        hashes: dict[str, bytes],
    ) -> None:
        project.snapshot = snapshot
        project.texts = hashes
        project.checked = time.monotonic()


def _collect(
    files: SourceFiles,
    deadline: float,
) -> tuple[dict[str, str], bool]:
    """The texts there was time for, and whether that is all of them."""

    texts: dict[str, str] = {}

    for path, text in files.texts():
        # Checked with a file in hand, so there certainly was another.
        if time.monotonic() > deadline:
            return texts, False

        texts[path] = text

    return texts, True
