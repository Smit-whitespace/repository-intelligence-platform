"""Tell whether an import was there before, when its old version can't show it.

RIP compares where the imports of a file lead before and after a change. If
the old version could not be read, or an import in it could not be followed,
that comparison would call an old import new. Here the import as it is written
decides instead: it is old if the old version imports the same name from a
module written the same way. So an import of a module that the old version
does not name always counts as new.
"""

import re
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from app.graph.edges import Resolved
    from app.graph.syntax import FileSyntax, ImportRef

Statement = tuple[int, int, str | None]
"""The lines and the name of an import, as in an ``ImportEdge``."""

_NO_NAME = (None, "*", "default")
"""What stands for a whole module, or for a name the text does not hold."""


def named_before(
    now: "FileSyntax",
    old: "FileSyntax | None",
    old_text: str | None,
    followed: "Resolved",
) -> set[Statement]:
    """The imports of ``now`` that its old version has, but could not show.

    ``followed`` is what the old imports lead to, as far as RIP could tell.
    ``old`` and ``old_text`` are None if the old version was not read.
    """

    found: set[Statement] = set()
    not_found: set[Statement] = set()

    for ref in now.imports:
        same = [item for item in old.imports if _is_same(item, ref)] if old else []

        if old and same:
            is_old = any(_was_lost(item, old.path, followed) for item in same)
        else:
            is_whole = old is not None and not old.partly_read
            is_old = (
                not is_whole
                and old_text is not None
                and _is_written(ref, now.language, old_text)
            )

        (found if is_old else not_found).add((ref.line, ref.end_line, ref.name))

    # Two imports on one line can look the same here; then both must be old.
    return found - not_found


def _is_same(one: "ImportRef", other: "ImportRef") -> bool:
    return (one.level, one.module, one.name) == (other.level, other.module, other.name)


def _was_lost(ref: "ImportRef", path: str, followed: "Resolved") -> bool:
    """Whether RIP could not follow the import, or not to its end."""

    if any(
        item.path == path and (item.line == ref.line or item.what == f'"{ref.module}"')
        for item in followed.not_followed
    ):
        return True

    return all(
        (edge.path, edge.line, edge.end_line, edge.name)
        != (path, ref.line, ref.end_line, ref.name)
        for edge in followed.edges
    )


def _is_written(ref: "ImportRef", language: str, text: str) -> bool:
    """Whether a text that was not parsed imports the same name and module."""

    if ref.name not in _NO_NAME and not re.search(rf"\b{re.escape(ref.name or '')}\b", text):
        return False

    module = re.escape("." * ref.level + ref.module)

    if language == "typescript":
        return _has(rf"\b(?:from|import|require)\s*\(?\s*(['\"`]){module}\1", text)

    if ref.name is not None:
        return _has(rf"(?:^|[:;])[ \t]*from\b[ \t]*{module}[ \t]*\bimport\b", text)

    statements = re.findall(r"(?:^|[:;])[ \t]*import[ \t]+([^#;\n]+)", text, re.MULTILINE)
    modules = {part.split()[0] for item in statements for part in item.split(",") if part.strip()}

    return ref.module in modules or _has(
        rf"\b(?:import_module|__import__)\(\s*(['\"]){module}\1", text
    )


def _has(pattern: str, text: str) -> bool:
    return re.search(pattern, text, re.MULTILINE) is not None
