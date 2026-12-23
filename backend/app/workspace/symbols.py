"""Python symbol extraction.

Definitions come from the graph's Python reader, which uses Python's own
``ast`` module, so they are exact for Python. Other languages are not
covered yet; results say which languages were searched, so a client
never mistakes "not found" for "does not exist".
"""

from dataclasses import dataclass
from pathlib import Path

from app.graph.python_reader import read_python
from app.graph.syntax import Unreadable
from app.workspace.models import (
    Symbol,
    SymbolKind,
)

PYTHON_SUFFIXES = frozenset(
    {
        ".py",
        ".pyi",
    },
)


@dataclass(frozen=True)
class _CacheKey:
    path: Path
    modified_ns: int
    size: int


class PythonSymbolExtractor:
    """Extract class, function and method definitions from Python files.

    Parsed results are cached per file and reused until the file's
    modification time or size changes, so repeated lookups on a large
    repository only re-parse edited files.
    """

    def __init__(
        self,
    ) -> None:
        self._cache: dict[Path, tuple[_CacheKey, list[Symbol] | None]] = {}

    def extract(
        self,
        absolute_path: Path,
        relative_path: str,
        source: str,
    ) -> list[Symbol] | None:
        """Return the file's symbols, or ``None`` if it does not parse."""

        stat = absolute_path.stat()

        key = _CacheKey(
            path=absolute_path,
            modified_ns=stat.st_mtime_ns,
            size=stat.st_size,
        )

        cached = self._cache.get(
            absolute_path,
        )

        if cached is not None and cached[0] == key:
            return cached[1]

        symbols: list[Symbol] | None

        try:
            syntax = read_python(
                relative_path,
                source,
            )

        except Unreadable:
            symbols = None

        else:
            symbols = [
                Symbol(
                    name=definition.name,
                    qualified_name=definition.qualified_name,
                    kind=SymbolKind(definition.kind),
                    is_async=definition.is_async,
                    path=relative_path,
                    start_line=definition.line,
                    end_line=definition.end_line,
                )
                for definition in syntax.definitions
                if definition.kind != "value"
            ]

        self._cache[absolute_path] = (
            key,
            symbols,
        )

        return symbols
