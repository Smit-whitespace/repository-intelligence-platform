"""Find a program to start, on ``PATH`` and never in the current folder.

Windows looks for a program in the current folder first, and so does Python's
``shutil.which`` there. On every system an empty or relative entry of ``PATH``
means a folder below the current one. RIP often stands in a repository that
somebody else wrote: a ``git.exe`` in it must never be run.
"""

import os
from collections.abc import Sequence

_IS_WINDOWS = os.name == "nt"


def folders_on_path() -> list[str]:
    """The folders on ``PATH`` that are written in full."""

    entries = os.environ.get("PATH", os.defpath).split(os.pathsep)

    return [
        folder
        for entry in entries
        if _is_in_full(folder := entry.strip('"') if _IS_WINDOWS else entry)
    ]


def find_program(name: str, endings: Sequence[str] = ("",)) -> str | None:
    """The full path of the first program called ``name`` on ``PATH``, or None.

    A folder on ``PATH`` that is the current one is left out too: a shell may
    have written ``.`` in full.
    """

    for folder in folders_on_path():
        for ending in endings:
            path = os.path.join(folder, name + ending)

            if _is_program(path) and not _is_current(folder):
                return path

    return None


def windows_endings(name: str) -> list[str]:
    """What Windows may add to ``name``, in its order. Nothing if it has an ending."""

    known = [item for item in os.environ.get("PATHEXT", ".EXE;.CMD;.BAT").split(";") if item]

    return [""] if name.lower().endswith(tuple(map(str.lower, known))) else known


def _is_in_full(folder: str) -> bool:
    # Without a drive, ``\tools`` is a folder on the current one.
    return os.path.isabs(folder) and (not _IS_WINDOWS or bool(os.path.splitdrive(folder)[0]))


def _is_program(path: str) -> bool:
    return os.path.exists(path) and not os.path.isdir(path) and os.access(path, os.X_OK)


def _is_current(folder: str) -> bool:
    try:
        return os.path.samefile(folder, os.curdir)
    except OSError:
        return False
