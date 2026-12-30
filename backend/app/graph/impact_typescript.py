"""What TypeScript functions and classes take, for ``impact_calls.py``.

Standard library only.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace

from app.graph.aliases import Aliases
from app.graph.call_change import (
    Parameters,
    change_for_callers,
    same_types,
    taken_by_rest,
)
from app.graph.resolver import Resolver
from app.graph.snapshot import Readings
from app.graph.syntax import Definition
from app.graph.typescript_joined import JoinedNames
from app.graph.typescript_terms import Above, Site, TypeScriptFile
from app.graph.typescript_uses import TYPESCRIPT
from app.graph.uses import CallShape, DefinitionKey, Use, is_test_path

CONSTRUCTOR = ".constructor"

# Among the members of a class that has one of its own.
_WRITTEN = ("constructor", False)


@dataclass(frozen=True)
class Signature:
    """One way to call a function, in any language."""

    parameters: Parameters
    # See ``Definition.other_types``.
    other_types: str = field(default="", compare=False)


def signatures_of(
    items: Sequence[Definition],
) -> list[Signature]:
    """What callers can see of all definitions of one name.

    Of an overloaded function they don't see the one with the body.
    """

    visible = [item for item in items if not item.has_body] or items

    return [
        Signature(item.parameters, item.other_types)
        for item in visible
        if item.parameters is not None
    ]


def signature_change(
    old: Sequence[Signature],
    new: Sequence[Signature],
) -> str | None:
    """What a caller of any old signature has to know.

    Each old one needs a new one that suits its callers: one with the
    same types, or else one that no other old signature is left with.
    """

    texts = {_as_text(item) for item in old}
    # New signatures that may be an old one with other types.
    free = [
        index for index, item in enumerate(new) if _as_text(item) not in texts
    ]

    for index, before in enumerate(old):
        changes = [_change(before, after) for after in new]
        suiting = [place for place, item in enumerate(changes) if item is None]

        if any(_has_same_types(before, new[place]) for place in suiting):
            continue

        other = next((place for place in suiting if place in free), None)

        if other is not None:
            free.remove(other)

            continue

        told = changes[index if len(old) == len(new) else -1]

        return told or next(
            (item for item in changes if item is not None),
            "no longer has one of its signatures",
        )

    return None


def constructor_change(
    old: Sequence[Signature],
    new: Sequence[Signature],
) -> str | None:
    """``signature_change`` when another constructor is written elsewhere.

    So no type was edited, and other types mean other callers.
    """

    change = signature_change(old, new)

    if change is None and not all(
        any(_has_same_types(before, after) for after in new) for before in old
    ):
        return "has a constructor with other types now"

    return change


def _change(
    old: Signature,
    new: Signature,
) -> str | None:
    return change_for_callers(
        old.parameters,
        new.parameters,
        "typescript",
    ) or taken_by_rest(old.parameters, new.parameters)


def _has_same_types(
    old: Signature,
    new: Signature,
) -> bool:
    return old.other_types == new.other_types and same_types(
        old.parameters,
        new.parameters,
    )


def _as_text(
    item: Signature,
) -> tuple[object, ...]:
    return (
        item.parameters,
        item.other_types,
        tuple(parameter.stated_type for parameter in item.parameters),
    )


class TypeScriptFacts:
    """The constructors of classes, before and after a change."""

    def __init__(
        self,
        old: Mapping[str, str],
        new: Mapping[str, str],
        readings: Readings,
        aliases: Aliases,
    ) -> None:
        self._texts = {True: old, False: new}
        self._readings = readings
        self._aliases = aliases
        self._known: dict[bool, _Classes] = {}

    def constructor(
        self,
        owner: DefinitionKey,
        *,
        old: bool = False,
    ) -> list[Signature]:
        """What ``new`` takes, bases included; empty if not known."""

        return self._classes(old=old).constructor(owner)

    def calls_without_one(
        self,
        owner: DefinitionKey,
    ) -> list[Use]:
        """The calls that would run a constructor of this class.

        For one that has none now: ``new``, also of the classes that
        inherit from it, and ``super()`` right below them.
        """

        return self._classes(old=False).calls_of(owner)

    def _classes(
        self,
        *,
        old: bool,
    ) -> "_Classes":
        if old not in self._known:
            texts = self._texts[old]
            files = {
                path: found
                for path, text in texts.items()
                if path.lower().endswith(TYPESCRIPT.suffixes)
                and isinstance(
                    found := self._readings.read(path, text, TYPESCRIPT),
                    TypeScriptFile,
                )
            }
            self._known[old] = _Classes(
                files,
                Resolver(
                    frozenset(texts),
                    {path: file.syntax for path, file in files.items()}.get,
                    self._aliases,
                ),
            )

        return self._known[old]


class _Classes:
    """The classes of a project, in one of its versions."""

    def __init__(
        self,
        files: Mapping[str, TypeScriptFile],
        resolver: Resolver,
    ) -> None:
        self._files = files
        self._names = JoinedNames(files, resolver)

    def constructor(
        self,
        owner: DefinitionKey,
    ) -> list[Signature]:
        seen: set[DefinitionKey] = set()
        current: DefinitionKey | None = owner

        while current is not None and current not in seen:
            path, name = current
            file = self._files.get(path)
            facts = None if file is None else file.classes.get(name)

            if file is None or facts is None:
                return []

            if _WRITTEN in facts.members:
                return signatures_of(
                    [
                        item
                        for item in file.syntax.definitions
                        if item.qualified_name == f"{name}{CONSTRUCTOR}"
                    ],
                )

            if not facts.has_base:
                return [Signature(())]

            seen.add(current)
            current = self._base(current)

        return []

    def calls_of(
        self,
        owner: DefinitionKey,
    ) -> list[Use]:
        owners = self._inheriting(owner)
        target = (owner[0], f"{owner[1]}{CONSTRUCTOR}")
        found: dict[Use, CallShape | None] = {}

        for path, file in self._files.items():
            for site in file.sites:
                if self._class_built(path, site) not in owners:
                    continue

                use = Use(
                    target,
                    path,
                    site.line,
                    site.end_line,
                    site.inside,
                    site.kind,
                )

                # Two calls on the same lines are one use.
                if found.setdefault(use, site.call) != site.call:
                    found[use] = None

        return sorted(
            (replace(use, call=call) for use, call in found.items()),
            key=lambda use: (is_test_path(use.path), use.path, use.line),
        )

    def _inheriting(
        self,
        owner: DefinitionKey,
    ) -> set[DefinitionKey]:
        """The class and those below that have no constructor either."""

        below: dict[DefinitionKey, list[DefinitionKey]] = {}

        for path, file in self._files.items():
            for name, facts in file.classes.items():
                base = self._base((path, name))

                if base is not None and _WRITTEN not in facts.members:
                    below.setdefault(base, []).append((path, name))

        found = {owner}
        waiting = [owner]

        while waiting:
            new = set(below.get(waiting.pop(), ())) - found
            found |= new
            waiting.extend(new)

        return found

    def _class_built(
        self,
        path: str,
        site: Site,
    ) -> DefinitionKey | None:
        """The class whose constructor a ``new`` or ``super()`` asks for."""

        term = site.term

        if isinstance(term.start, Above):
            return (
                self._base((path, term.start.class_name))
                if term.members == _WRITTEN[:1] and not term.start.is_static
                else None
            )

        if not site.builds:
            return None

        try:
            value = self._names.meaning(path, term).value

        except RecursionError:
            return None

        return value if isinstance(value, tuple) else None

    def _base(
        self,
        owner: DefinitionKey,
    ) -> DefinitionKey | None:
        try:
            return self._names.base(owner)

        except RecursionError:
            return None
