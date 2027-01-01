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
#
# The text is cut into words, strings and single characters, and the statements
# are read from those. So a string is one piece, and nothing in it can be taken
# for code. Each pattern below starts with a character of its own and takes
# every character once, and no statement is read past the start of the next one:
# the time grows with the length of the text only.

# A string ends with its line, closed or not, unless a backslash is the last
# character of the line: then it goes on in the next one.
_STRING = (
    r"""(?:"(?:[^"\\\n]|\\(?:\r\n|.))*+"?"""
    r"""|'(?:[^'\\\n]|\\(?:\r\n|.))*+'?)"""
)

_TYPESCRIPT_TOKEN = re.compile(
    rf"[\w$]++|{_STRING}|`(?:[^`\\]|\\.)*+`?|//[^\n]*+|/\*(?:[^*]|\*(?!/))*+(?:\*/)?|\S",
    re.DOTALL,
)
_PYTHON_TOKEN = re.compile(
    r"\w++"
    r'|"""(?:[^"\\]|\\.|"(?!""))*+(?:""")?'
    r"|'''(?:[^'\\]|\\.|'(?!''))*+(?:''')?"
    rf"|{_STRING}|\#[^\n]*+|\\\r?\n|\n|\S",
    re.DOTALL,
)
_CLAUSE = frozenset("{},*")


def _in_typescript(text: str) -> Iterator[Written]:
    tokens = [
        token
        for token in _TYPESCRIPT_TOKEN.findall(text)
        if not token.startswith(("//", "/*"))
    ]
    # So that looking ahead needs no check for the end.
    tokens += ["", "", ""]

    for at, token in enumerate(tokens):
        if token not in ("import", "export", "require") or (at and tokens[at - 1] == "."):
            continue

        if token != "export" and tokens[at + 1] == "(":
            if (module := _quoted(tokens[at + 2])) and tokens[at + 3] in (",", ")"):
                yield module, None

        elif token == "import" and (module := _quoted(tokens[at + 1])):
            yield module, None

        elif token != "require":
            yield from _from_module(tokens, at + 1)


def _from_module(tokens: list[str], start: int) -> Iterator[Written]:
    """The names in ``{ a, b } from "m"``, the words before it left out."""

    for at in range(start, len(tokens)):
        token = tokens[at]

        if token == "from" and (module := _quoted(tokens[at + 1])):
            for name in _names_in_clause(tokens[start:at]) or [None]:
                yield module, name
            return

        if token in ("import", "export") or not (token in _CLAUSE or _is_word(token)):
            return


def _names_in_clause(clause: list[str]) -> list[str | None]:
    if clause[0:1] == ["type"] and clause[1:2] not in ([], [","]):
        clause = clause[1:]

    names: list[str | None] = []
    in_braces = False
    is_first = True

    for at, token in enumerate(clause):
        if token in "{},":
            in_braces = token == "{" or (in_braces and token == ",")
            is_first = True
        elif is_first and not (in_braces and token == "type" and _names_a_type(clause, at)):
            names.append(token if in_braces or token == "*" else "default")
            is_first = False

    return names


def _names_a_type(clause: list[str], at: int) -> bool:
    """Whether ``type`` stands before a name, and is not one itself."""

    return clause[at + 1 : at + 2] not in ([], [","], ["}"], ["as"])


def _in_python(text: str) -> Iterator[Written]:
    tokens = [
        token
        for token in _PYTHON_TOKEN.findall(text.removeprefix("\ufeff"))
        if not token.startswith("#") and token not in ("\\\n", "\\\r\n")
    ]
    tokens += ["\n", "\n"]

    for at, token in enumerate(tokens):
        if token in ("import_module", "__import__") and tokens[at + 1] == "(":
            argument = _after_lines(tokens, at + 2)
            module = _quoted(tokens[argument])

            if (
                module
                and tokens[_after_lines(tokens, argument + 1)] in (",", ")")
                and _is_the_importer(tokens, at)
            ):
                yield module, None

        elif at and tokens[at - 1] not in ("\n", ":", ";"):
            continue

        elif token == "import":
            for module in _first_names(tokens, at + 1, "\n:;"):
                yield module, None

        elif token == "from":
            end = at + 1
            while tokens[end] == "." or (_is_word(tokens[end]) and tokens[end] != "import"):
                end += 1

            if tokens[end] == "import":
                module = "".join(tokens[at + 1 : end])
                is_open = tokens[end + 1] == "("
                stop = "()" if is_open else "\n:;("
                for name in _first_names(tokens, end + 1 + is_open, stop):
                    yield module, name


def _after_lines(tokens: list[str], at: int) -> int:
    """The place of the first token from ``at`` on that is no line end."""

    while at < len(tokens) - 1 and tokens[at] == "\n":
        at += 1

    return at


def _is_the_importer(tokens: list[str], at: int) -> bool:
    """Whether the word is Python's own function, and not ``other.import_module``."""

    if not at or tokens[at - 1] != ".":
        return True

    return (
        tokens[at] == "import_module"
        and tokens[max(at - 2, 0)] == "importlib"
        and tokens[max(at - 3, 0)] != "."
    )


def _first_names(tokens: list[str], start: int, stop: str) -> Iterator[str]:
    """``a.b`` and ``c`` of ``a.b as x, c``, up to one of the characters in ``stop``."""

    name: list[str] = []
    is_named = False

    for at in range(start, len(tokens)):
        token = tokens[at]

        if token in stop or token == ",":
            if name:
                yield "".join(name)
            if token != ",":
                return
            name, is_named = [], False
        elif token == "as":
            is_named = True
        elif token != "\n" and not is_named:
            name.append(token)


def _is_word(token: str) -> bool:
    return token[:1].isalnum() or token[:1] in ("_", "$")


def _quoted(token: str) -> str | None:
    """The text of a whole string, or None if the token is something else."""

    is_string = len(token) > 2 and token[0] in "\"'`" and token[-1] == token[0]

    return token[1:-1] if is_string else None
