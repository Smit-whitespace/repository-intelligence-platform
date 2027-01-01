"""Read tsconfig.json files and the like, and the files they extend.

The files are only read as data: nothing in them is run, no package is
looked at, and no path leads out of the repository. Whatever is wrong
with a file becomes a problem, never an exception. Light: the commit hook
loads this file.
"""

import json
import re
from collections.abc import Callable, Collection, Iterator
from dataclasses import dataclass, field

from app.core.security.secret_files import is_secret_like_name
from app.graph.edges import NotFollowed

_MAX_CHARACTERS = 1_000_000
_SHOWN_CHARACTERS = 100
# For each file; the others are only counted.
_MAX_PROBLEMS = 20

# The folder of the configuration that is used, in a file it extends.
CONFIG_DIR = "${configDir}"

_STRING = r'"[^"\\\n]*(?:\\.[^"\\\n]*)*"?'
_COMMENT = re.compile(rf"({_STRING})|//[^\n]*|/\*.*?(?:\*/|\Z)", re.DOTALL)
_LAST_COMMA = re.compile(rf"({_STRING})|,(?=\s*[}}\]])")

_RELATIVE = re.compile(r"\.\.?(?:[/\\]|$)")
_ROOTED = re.compile(r"/|[A-Za-z]:")


def is_relative(
    module: str,
) -> bool:
    return _RELATIVE.match(module) is not None


def inside(
    folder: str,
    written: str,
) -> str | None:
    """The path ``written`` means in ``folder``; None if not in the repository.

    It ends with ``/`` where only a folder can be meant. The repository
    itself is the empty text.
    """

    if "\\" in written or _ROOTED.match(written):
        return None

    parts = folder.split("/") if folder else []

    for part in written.split("/"):
        if part == "..":
            if not parts:
                return None

            parts.pop()

        elif part not in {"", "."}:
            parts.append(part)

    is_folder = parts and written.rpartition("/")[2] in {"", ".", ".."}

    return "/".join(parts) + ("/" if is_folder else "")


@dataclass(frozen=True)
class Document:
    """The text of one configuration file and the object in it."""

    path: str
    text: str = ""
    content: dict[str, object] = field(default_factory=dict)

    @property
    def folder(
        self,
    ) -> str:
        return self.path.rpartition("/")[0]


# A setting, and the file it is written in.
Settings = dict[str, tuple[object, Document]]


class ConfigFiles:
    """The configuration files of a repository, each read once."""

    def __init__(
        self,
        paths: Collection[str],
        read: Callable[[str], str | None],
    ) -> None:
        self._paths = frozenset(paths)
        self._read = read
        self._documents: dict[str, Document] = {}
        self._extends: dict[str, list[Document]] = {}

        # What is wrong with each file, with its line. A dict keeps the
        # order and drops repeats.
        self._problems: dict[str, dict[str, int]] = {}

    @property
    def problems(
        self,
    ) -> tuple[NotFollowed, ...]:
        """What is wrong with the files read so far."""

        listed: list[NotFollowed] = []

        for path, problems in self._problems.items():
            shown = list(problems.items())[:_MAX_PROBLEMS]
            more = len(problems) - len(shown)

            listed.extend(NotFollowed(path, line, what) for what, line in shown)

            if more:
                what = f"and {more} more problem{'s' if more > 1 else ''}"
                last = max(line for _, line in shown)

                listed.append(NotFollowed(path, last, what))

        return tuple(listed)

    def document(
        self,
        path: str,
    ) -> Document:
        if path not in self._documents:
            text = self._read(path)

            if text is None:
                self._report(path, "could not be read")

            self._documents[path] = (
                Document(path)
                if text is None
                else Document(path, text, self._content(path, text))
            )

        return self._documents[path]

    def settings(
        self,
        document: Document,
    ) -> Settings:
        """The settings of a file and all it extends, the first one wins.

        A file comes before those it extends, and of these the last one
        first. So a file that is reached again has nothing to add, which
        also ends a circle.
        """

        settings: Settings = {}
        seen: set[str] = set()
        waiting = [document]

        while waiting:
            current = waiting.pop()

            if current.path in seen:
                continue

            seen.add(current.path)
            options = current.content.get("compilerOptions")

            if isinstance(options, dict):
                for key in ("baseUrl", "paths", "outDir", "declarationDir"):
                    if key in options:
                        settings.setdefault(key, (options[key], current))

            for key in ("files", "include", "exclude"):
                if key in current.content:
                    settings.setdefault(key, (current.content[key], current))

            waiting.extend(self._extended(current))

        return settings

    def _extended(
        self,
        document: Document,
    ) -> list[Document]:
        if document.path not in self._extends:
            value = document.content.get("extends")
            listed = value if isinstance(value, list) else [value]
            found: list[Document] = []

            for written in listed if value is not None else []:
                if (
                    isinstance(written, str)
                    and not is_relative(written)
                    and not _ROOTED.match(written)
                ):
                    self.problem(document, "extends", written, "is a package")
                    continue

                path = self._linked(document, "extends", written)

                if path is not None:
                    found.append(self.document(path))

            self._extends[document.path] = found

        return self._extends[document.path]

    def references(
        self,
        document: Document,
    ) -> Iterator[str]:
        value = document.content.get("references")

        if value is not None and not isinstance(value, list):
            self.wrong_form(document, "references")
            return

        for item in value or ():
            path = self._linked(
                document,
                "references",
                item.get("path") if isinstance(item, dict) else None,
            )

            if path is not None:
                yield path

    def _linked(
        self,
        document: Document,
        key: str,
        written: object,
    ) -> str | None:
        """The configuration file a setting names, if it may be read."""

        if not isinstance(written, str):
            self.wrong_form(document, key)
            return None

        place = inside(document.folder, written)
        names: tuple[str, ...] = ()

        if place is not None:
            if key == "extends":
                names = (place, f"{place}.json")

            elif place.endswith(".json"):
                names = (place,)

            else:
                names = (join(place, "tsconfig.json"),)

        path = next((name for name in names if name in self._paths), None)

        if path is None:
            self.problem(document, key, written, "is not in the repository")

        elif is_secret_like_name(path.rpartition("/")[2]):
            self.problem(document, key, written, "may hold credentials")
            return None

        return path

    def _content(
        self,
        path: str,
        text: str,
    ) -> dict[str, object]:
        if len(text) > _MAX_CHARACTERS:
            self._report(path, "too large to read")
            return {}

        plain = _plain_json(text)
        content: object = {}

        if plain.strip():
            try:
                content = json.loads(plain)

            except RecursionError:
                self._report(path, "too deeply nested to read")

            # Wider than JSONDecodeError: a number of thousands of digits
            # raises a plain ValueError.
            except ValueError as error:
                line = getattr(error, "lineno", 1)

                self._report(path, "not valid JSON", lambda: line)

        if not isinstance(content, dict):
            self._report(path, "not a JSON object")
            return {}

        options = content.get("compilerOptions")

        if options is not None and not isinstance(options, dict):
            self.wrong_form(Document(path, text), "compilerOptions")

        return content

    def wrong_form(
        self,
        document: Document,
        key: str,
    ) -> None:
        self._report(
            document.path,
            f'"{key}" has the wrong form',
            lambda: _line_of(document.text, key),
        )

    def problem(
        self,
        document: Document,
        key: str,
        written: str,
        why: str,
    ) -> None:
        shown = written[:_SHOWN_CHARACTERS]

        self._report(
            document.path,
            f'{key} "{shown}", which {why}',
            lambda: _line_of(document.text, written),
        )

    def too_many(
        self,
        document: Document,
        key: str,
        limit: int,
    ) -> None:
        self._report(
            document.path,
            f'"{key}" has more than {limit} patterns, and the rest is left out',
            lambda: _line_of(document.text, key),
        )

    def too_long(
        self,
        document: Document,
        key: str,
        limit: int,
    ) -> None:
        self._report(
            document.path,
            f'"{key}" has a pattern of more than {limit} characters, '
            "which is left out",
            lambda: _line_of(document.text, key),
        )

    def _report(
        self,
        path: str,
        what: str,
        line: Callable[[], int] = lambda: 1,
    ) -> None:
        """``line`` is only asked for a problem that will be listed."""

        problems = self._problems.setdefault(path, {})

        if what not in problems:
            problems[what] = line() if len(problems) < _MAX_PROBLEMS else 0


def _plain_json(
    text: str,
) -> str:
    """The text without comments and trailing commas, on the same lines."""

    without_comments = _COMMENT.sub(
        lambda match: match[1] or " " + "\n" * match[0].count("\n"),
        text.removeprefix("\ufeff"),
    )

    return _LAST_COMMA.sub(lambda match: match[1] or "", without_comments)


def _line_of(
    text: str,
    written: str,
) -> int:
    """The line a text first stands on in a JSON file; 1 if it is not found."""

    position = text.find(json.dumps(written, ensure_ascii=False))

    return text.count("\n", 0, max(position, 0)) + 1


def anchored(
    written: str,
    folder: str,
    config_dir: str,
) -> tuple[str, str]:
    """The folder a path starts from, and the path from there."""

    if written.startswith(CONFIG_DIR):
        return config_dir, f".{written.removeprefix(CONFIG_DIR)}"

    return folder, written


def join(
    folder: str,
    name: str,
) -> str:
    return f"{folder.rstrip('/')}/{name}" if folder else name
