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
