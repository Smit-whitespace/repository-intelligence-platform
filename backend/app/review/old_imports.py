"""Tell whether an import was there before, when its old version can't show it.

An import is new unless the version before the change leads from the same file
to the same place. There are two exceptions, because RIP itself could not see
where the old import led:

1. The old version of the file could not be read, or only in part.
2. For TypeScript, a configuration file that gives the names of its imports
   could not be read, and the import is not relative.

In both, the old version must import the same name from a module written the
same way, in one statement. Whatever else led nowhere before, and leads to a
forbidden file now, was made real by this change and is new.
"""

import re
from collections.abc import Callable, Collection, Iterator
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from app.graph.edges import ImportEdge
    from app.graph.syntax import FileSyntax, ImportRef

Statement = tuple[int, int, str | None]
"""The lines and the name of an import, as in an ``ImportEdge``."""

Written = tuple[str, str | None]
"""A module as it is written, and the name imported from it, as in an ``ImportRef``."""


def named_before(
    now: "FileSyntax",
    old: "FileSyntax | None",
    old_text: str | None,
    old_edges: "Collection[ImportEdge]",
    is_configuration_broken: Callable[[], bool],
) -> set[Statement]:
    """The imports of ``now`` that its old version has, but could not show.

    ``old`` and ``old_text`` are None if the old version was not read.
    ``is_configuration_broken`` is asked about the old version of a TypeScript file.
    """

    old_names: set[Written] = set()

    if old_text is not None and (old is None or old.partly_read):
        read = _in_typescript if now.language == "typescript" else _in_python
        old_names.update(read(old_text))

    if old and old.language == "typescript" and is_configuration_broken():
        old_names |= _without_an_edge(old, old_edges)

    is_old: dict[Statement, bool] = {}

    for ref in now.imports:
        statement = (ref.line, ref.end_line, ref.name)
        # Two imports on one line can look the same here; then both must be old.
        is_old[statement] = is_old.get(statement, True) and _written(ref) in old_names

    return {statement for statement, holds in is_old.items() if holds}


def is_configuration_broken(
    path: str, paths: Collection[str], read: Callable[[str], str | None]
) -> bool:
    """Whether a configuration that counts for ``path`` could not be read or parsed.

    These are the nearest tsconfig.json or jsconfig.json, what it extends and
    the projects it refers to.
    """

    from app.graph.tsconfig import ConfigFiles

    nearest = _nearest_configuration(path, paths)

    if nearest is None:
        return False

    files = ConfigFiles(paths, read)
    waiting = [nearest]

    # Grows while it is walked.
    for name in waiting:
        document = files.document(name)
        files.settings(document)
        waiting += [item for item in files.references(document) if item not in waiting]

    # A file with a smaller mistake has a problem too, but also content.
    return any(not files.document(item.path).content for item in files.problems)


def _nearest_configuration(path: str, paths: Collection[str]) -> str | None:
    folder = path

    while folder:
        folder = folder.rpartition("/")[0]

        for name in ("tsconfig.json", "jsconfig.json"):
            candidate = f"{folder}/{name}" if folder else name

            if candidate in paths:
                return candidate

    return None


def _written(ref: "ImportRef") -> Written:
    return "." * ref.level + ref.module, ref.name


def _without_an_edge(old: "FileSyntax", edges: "Collection[ImportEdge]") -> set[Written]:
    """The imports of ``old`` that are not relative and lead nowhere."""

    from app.graph.tsconfig import is_relative

    found = {
        (edge.line, edge.end_line, edge.name) for edge in edges if edge.path == old.path
    }
    followed = {
        _written(ref) for ref in old.imports if (ref.line, ref.end_line, ref.name) in found
    }

    return {
        _written(ref) for ref in old.imports if not is_relative(ref.module)
    } - followed


# --- the imports in a text that could not be parsed -------------------------------

# One that is not closed ends with its line, so no text is looked at twice.
_SHORT = r""""(?:[^"\\\n]|\\.)*"?|'(?:[^'\\\n]|\\.)*'?"""

_TYPESCRIPT_NOISE = re.compile(
    rf"{_SHORT}|`(?:[^`\\]|\\.)*`?|//[^\n]*|/\*.*?(?:\*/|\Z)", re.DOTALL
)
_PYTHON_NOISE = re.compile(
    rf'"""(?:[^\\]|\\.)*?(?:"""|\Z)|\'\'\'(?:[^\\]|\\.)*?(?:\'\'\'|\Z)|{_SHORT}|#[^\n]*',
    re.DOTALL,
)

_FROM_MODULE = re.compile(
    r"(?<![\w$.])(?:import|export)\b((?:(?!\b(?:import|export)\b)[\w$\s{},*])*?)"
    r"\bfrom\s*(['\"])([^'\"\s]+)\2"
)
_WHOLE_MODULE = re.compile(
    r"(?<![\w$.])(?:import\s*(['\"])([^'\"\s]+)\1"
    r"|(?:import|require)\s*\(\s*(['\"`])([^'\"`\s]+)\3)"
)
_TYPE_ONLY = re.compile(r"\s*type\s+(?=[\w$*{])")

_PYTHON_FROM = re.compile(
    r"(?:^|[:;])[ \t]*from\b[ \t]*(\.*)[ \t]*([\w.]*)[ \t]*\bimport\b[ \t]*"
    r"(?:\(([^()]*)|([^;\n(]*))",
    re.MULTILINE,
)
_PYTHON_IMPORT = re.compile(r"(?:^|[:;])[ \t]*import[ \t]+([^;\n]+)", re.MULTILINE)
_PYTHON_CALL = re.compile(r"\b(?:import_module|__import__)\s*\(\s*(['\"])([^'\"\s]+)\1")


def _without_noise(noise: re.Pattern[str], text: str) -> str:
    """The text without comments, and without strings that can't name a module."""

    def kept(match: re.Match[str]) -> str:
        found = match[0]
        is_module = found[0] in "\"'`" and not re.search(r"\s", found)
        return found if is_module else " "

    return noise.sub(kept, text)


def _in_typescript(text: str) -> Iterator[Written]:
    code = _without_noise(_TYPESCRIPT_NOISE, text)

    for clause, _, module in _FROM_MODULE.findall(code):
        clause = _TYPE_ONLY.sub("", clause, count=1)
        outside, _, inside = clause.partition("{")
        inside, _, rest = inside.partition("}")
        names: list[str | None] = [
            *("*" if name[0] == "*" else "default" for name in _first_words(outside + rest)),
            *_first_words(re.sub(r"\btype\s+(?=[\w$])(?!as\b)", "", inside)),
        ]

        for name in names or [None]:
            yield module, name

    for _, module, _, called in _WHOLE_MODULE.findall(code):
        yield module or called, None


def _in_python(text: str) -> Iterator[Written]:
    code = _without_noise(_PYTHON_NOISE, text).replace("\\\n", " ")

    for dots, module, in_brackets, names in _PYTHON_FROM.findall(code):
        for name in _first_words(in_brackets or names):
            yield dots + module, name

    for modules in _PYTHON_IMPORT.findall(code):
        for module in _first_words(modules):
            yield module, None

    for _, module in _PYTHON_CALL.findall(code):
        yield module, None


def _first_words(listed: str) -> list[str]:
    """``a`` and ``b`` of ``a as x, b``."""

    return [part.split()[0] for part in listed.split(",") if part.strip()]
