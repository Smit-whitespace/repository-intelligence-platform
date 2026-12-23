"""What a reader finds in one source file.

Standard library only: the commit hook loads this file, so it must stay
light. Every reader (Python, TypeScript) fills the same types, and the
import resolver, the rules and the impact check work on them.
"""

from dataclasses import dataclass
from typing import Literal


@dataclass(frozen=True)
class Parameter:
    name: str
    kind: Literal["positional", "keyword", "args", "kwargs"]
    required: bool


@dataclass(frozen=True)
class Definition:
    name: str  # "chat"
    qualified_name: str  # "ChatService.chat"
    kind: Literal["class", "function", "method", "value"]
    line: int
    end_line: int  # decorators included
    # None for classes and values; self and cls are left out.
    parameters: tuple[Parameter, ...] | None
    is_async: bool = False
    # "@router.post" for a decorator written as obj.name(...)
    called_by: str | None = None


@dataclass(frozen=True)
class ImportRef:
    module: str  # "app.chat.models", "../lib/x"
    level: int  # leading dots; 0 in TypeScript
    # The imported name; None for a whole module, "*" for all, "default".
    name: str | None
    alias: str | None
    line: int
    end_line: int
    is_reexport: bool = False  # TypeScript `export ... from`


@dataclass(frozen=True)
class FileSyntax:
    path: str
    language: Literal["python", "typescript"]
    definitions: tuple[Definition, ...]
    imports: tuple[ImportRef, ...]
    # ("indexing.indexer.X", line): a dotted use of an imported module.
    module_uses: tuple[tuple[str, int], ...]
    # TypeScript: (exported name, name in this file).
    exports: tuple[tuple[str, str], ...] = ()
    partly_read: bool = False


class Unreadable(Exception):
    """A file that cannot be read; ``reason`` is a fixed sentence."""

    def __init__(
        self,
        reason: str,
    ) -> None:
        super().__init__(reason)

        self.reason = reason
