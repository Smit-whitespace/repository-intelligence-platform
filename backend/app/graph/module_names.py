"""What a file is called in the imports of it.

Standard library only: the commit hook loads this file.
"""

from collections.abc import Collection

from app.graph.typescript_paths import ENDINGS


def module_name(
    path: str,
) -> str:
    """The last part of what an import of this file says."""

    return _module(path).rpartition("/")[2]


def is_folder_left(
    path: str,
    paths: Collection[str],
) -> bool:
    """Whether Python can still import a file that is gone, as a folder.

    It needs no ``__init__.py``: ``a/b.py`` is enough for ``import a``.
    """

    folder = f"{_module(path)}/"

    return path.endswith(".py") and any(
        other.startswith(folder) for other in paths
    )


def is_module_gone(
    path: str,
    name: str | None,
    before: Collection[str],
    now: Collection[str],
    paths: Collection[str],
) -> bool:
    """Whether an import that led to a file that is gone fails.

    ``name`` is what it takes from the module, None for the module itself.
    ``before`` and ``now`` are the files it leads to, ``paths`` all files.
    """

    if not now:
        return name not in {None, module_name(path)} or not is_folder_left(
            path,
            paths,
        )

    # Reached through another file, or the module is elsewhere now.
    return not set(now) <= set(before) and not any(
        module_name(target) == module_name(path)
        or (path.endswith(".py") and target.startswith(f"{_module(path)}/"))
        for target in now
    )


def same_module(
    path: str,
    paths: Collection[str],
) -> str | None:
    """The file that imports of ``path`` reach now that it is gone.

    ``a.py`` can become ``a/__init__.py``, and ``a.ts`` ``a.tsx``.
    """

    module = _module(path)
    choices = (
        [f"{module}.py", f"{module}/__init__.py"]
        if path.endswith(".py")
        else [
            f"{module}{middle}{ending}"
            for middle in ("", "/index")
            for ending in ENDINGS
        ]
    )

    return next((item for item in choices if item in paths), None)


def _module(
    path: str,
) -> str:
    """The path without its ending, and of a package its folder."""

    if path.endswith(".py"):
        return path.removesuffix(".py").removesuffix("/__init__")

    # The longest: ``.d.ts`` also ends with ``.ts``.
    ending = max(
        (item for item in ENDINGS if path.lower().endswith(item)),
        key=len,
        default="",
    )

    return path[: len(path) - len(ending)].removesuffix("/index")
