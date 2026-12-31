"""What a reader finds in one source file.

Standard library only: the commit hook loads this file, so it must stay
light. Every reader (Python, TypeScript) fills the same types, and the
import resolver, the rules and the impact check work on them.
"""

from dataclasses import dataclass, field
from typing import Literal


@dataclass(frozen=True)
class Parameter:
    name: str
    kind: Literal["positional", "keyword", "args", "kwargs"]
    required: bool
    # Before ``/``: a Python caller can't use its name.
    is_positional_only: bool = False
    # ``: string``, as it is written; in Python in one form for each type.
    # In TypeScript also the default that gives the type, ``= 1``. It is
    # only good for telling whether it changed.
    stated_type: str = field(default="", compare=False)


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
    # TypeScript: the type parameters and the type of ``this``, which no
    # parameter shows. Like ``Parameter.stated_type``. A constructor has
    # those of its class.
    other_types: str = field(default="", compare=False)
    # TypeScript: False for ``function f(): void;``, a signature only.
    has_body: bool = field(default=True, compare=False)
    # TypeScript: who may use a member of a class.
    access: Literal["public", "protected", "private"] = field(
        default="public",
        compare=False,
    )


# The file is not there, or it lacks the name. Python raises a
# ModuleNotFoundError for the first and an ImportError for the second.
ImportFailure = Literal["file", "name"]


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
    # Python: failures that the code goes on after, by an
    # `except ImportError`, for example.
    may_fail: frozenset[ImportFailure] = frozenset()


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
    # Python: names of the file that neither a definition nor an import
    # gives it, such as the ``x`` of ``for x in y``.
    other_names: frozenset[str] = frozenset()
    # The file can have names that its text does not show, as after
    # ``globals()[name] = …`` or ``module.exports = …``.
    has_unknown_names: bool = False


class Unreadable(Exception):
    """A file that cannot be read; ``reason`` is a fixed sentence."""

    def __init__(
        self,
        reason: str,
    ) -> None:
        super().__init__(reason)

        self.reason = reason
