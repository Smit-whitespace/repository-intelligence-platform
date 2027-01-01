"""What a reader finds in one source file.

Standard library only: the commit hook loads this file, so it must stay
light. Every reader (Python, TypeScript) fills the same types, and the
import resolver, the rules and the impact check work on them.
"""

from bisect import bisect_right
from collections.abc import Collection, Iterable
from dataclasses import dataclass, field
from functools import cached_property
from itertools import accumulate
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
    # TypeScript: an object written out as ``{...}``, without a ``...other``
    # or ``[key]`` in it, so that it has no member but those listed.
    shows_members: bool = field(default=False, compare=False)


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
    # False for what loads a module and gives the file no name:
    # ``import_module("a.b")``, and ``import "./x"`` in TypeScript.
    binds: bool = True


def bound_name(
    ref: ImportRef,
) -> str | None:
    """The name an import gives to the file it is in, if it shows one.

    Every part of the graph asks here. ``import a.b`` gives ``a``, and
    ``import *`` names that only the other file knows.
    """

    if not ref.binds:
        return None

    if ref.alias or ref.name == "*":
        return ref.alias

    return ref.name or ref.module.partition(".")[0]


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

    @cached_property
    def lookup(
        self,
    ) -> "Lookup":
        """The same by name, made when it is first asked for."""

        return Lookup(self)


class Lookup:
    """What a file has under a name, without a walk through its lists.

    A generated file can have thousands of names, and every one of them
    can be asked about. Nothing here may be changed.
    """

    def __init__(
        self,
        syntax: FileSyntax,
    ) -> None:
        self.definitions = _grouped(
            (item.qualified_name, item) for item in syntax.definitions
        )
        # TypeScript: a name in this file -> those it is exported as.
        self.exported_as = _grouped(
            (local, exported) for exported, local in syntax.exports
        )
        self.exported = frozenset(exported for exported, _ in syntax.exports)
        self.imports = ImportsByName(syntax.imports)
        # Without those in a function or class: they give the file no name.
        self.top_imports = ImportsByName(_outside_definitions(syntax))
        # ``export ... from``.
        self.passed_on = ImportsByName(
            [ref for ref in syntax.imports if ref.is_reexport],
        )


class ImportsByName:
    """Imports in the order of the file, and by the name each gives."""

    def __init__(
        self,
        refs: Collection[ImportRef],
    ) -> None:
        self.all = tuple(refs)
        # ``import *``, and in TypeScript ``export * from``.
        self.stars = tuple(
            ref for ref in refs if ref.name == "*" and ref.alias is None
        )
        self.named = _grouped(
            (name, ref) for ref in refs if (name := bound_name(ref))
        )

    @cached_property
    def _order(
        self,
    ) -> dict[int, int]:
        return {id(ref): place for place, ref in enumerate(self.all)}

    def giving(
        self,
        name: str,
    ) -> list[ImportRef]:
        """Those that give this name, or may do so as ``import *``."""

        return sorted(
            [*self.stars, *self.named.get(name, ())],
            key=lambda ref: self._order[id(ref)],
        )


def _grouped[T](
    pairs: Iterable[tuple[str, T]],
) -> dict[str, list[T]]:
    found: dict[str, list[T]] = {}

    for name, item in pairs:
        found.setdefault(name, []).append(item)

    return found


def _outside_definitions(
    syntax: FileSyntax,
) -> list[ImportRef]:
    places = sorted(
        (item.line, item.end_line)
        for item in syntax.definitions
        if item.kind != "value"
    )
    starts = [line for line, _ in places]
    # How far down any definition goes that starts up to there.
    ends = list(accumulate((end for _, end in places), max))

    return [
        ref
        for ref in syntax.imports
        if not (count := bisect_right(starts, ref.line))
        or ends[count - 1] < ref.line
    ]


class Unreadable(Exception):
    """A file that cannot be read; ``reason`` is a fixed sentence."""

    def __init__(
        self,
        reason: str,
    ) -> None:
        super().__init__(reason)

        self.reason = reason
