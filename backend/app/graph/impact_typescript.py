"""What TypeScript functions and classes take, for ``impact_calls.py``.

Standard library only.
"""

from collections.abc import Iterable, Iterator, Mapping, Sequence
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
from app.graph.typescript_scopes import VALUE
from app.graph.typescript_terms import Above, Site, Term, TypeScriptFile
from app.graph.typescript_uses import TYPESCRIPT
from app.graph.uses import CallShape, DefinitionKey, Use, is_test_path

CONSTRUCTOR = ".constructor"

# Among the members of a class that has one of its own.
_WRITTEN = ("constructor", False)

# From the most callers to the fewest.
_ACCESS = ("public", "protected", "private")

# Of one file: qualified name -> its definitions.
ByName = Mapping[str, Sequence[Definition]]


@dataclass(frozen=True)
class Signature:
    """One way to call a function, in any language."""

    parameters: Parameters
    # See ``Definition.other_types``.
    other_types: str = field(default="", compare=False)


def is_class(
    name: str,
    *versions: ByName,
) -> bool:
    """Whether this is a class in each version, by its definitions."""

    return all(
        any(item.kind == "class" for item in items.get(name, ()))
        for items in versions
    )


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

    Each old one needs a new one that suits its callers. It goes with the
    one that shares the most types from the left. That may state other
    types only if it is no other old one, and none was added or removed.
    """

    texts = {_as_text(item) for item in old}
    # New signatures that may be an old one with other types.
    free = [
        index for index, item in enumerate(new) if _as_text(item) not in texts
    ]

    for index, before in enumerate(old):
        changes = [_change(before, after) for after in new]

        if any(
            change is None and _has_same_types(before, after)
            for change, after in zip(changes, new, strict=True)
        ):
            continue

        # Of those that share as many: one that fits, then the same place.
        best = max(
            range(len(new)),
            key=lambda place: (
                _types_shared(before, new[place]),
                changes[place] is None and place in free,
                place == index,
            ),
        )

        if changes[best] is None and best in free and len(old) == len(new):
            free.remove(best)

            continue

        return changes[best] or "no longer has one of its signatures"

    return None


def constructor_change(
    old: Sequence[Signature],
    new: Sequence[Signature],
) -> str | None:
    """``signature_change`` when another constructor is written elsewhere.

    So no type was edited, and other types mean other callers. Either may
    not be known.
    """

    if not old:
        return "has a constructor of its own now"

    if not new:
        return "no longer has a constructor of its own"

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


def _types_shared(
    old: Signature,
    new: Signature,
) -> int:
    """How many of the first parameters state the same type."""

    count = 0

    for before, after in zip(old.parameters, new.parameters, strict=False):
        if not before.stated_type or before.stated_type != after.stated_type:
            break

        count += 1

    return count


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

        return list(self._classes(old=False).calls_of(owner))

    def new_access(
        self,
        name: str,
        old: tuple[str, ByName],
        new: tuple[str, ByName],
    ) -> str | None:
        """Whether fewer places may call a constructor now.

        ``old`` and ``new`` are the definitions of its file, by name.
        """

        owner = name.removesuffix(CONSTRUCTOR)

        if (
            owner == name
            or not new[0].lower().endswith(TYPESCRIPT.suffixes)
            or not is_class(owner, old[1], new[1])
        ):
            return None

        found = []

        for (path, items), is_old in ((old, True), (new, False)):
            # Joining the files is only worth it for an inherited one.
            written = items.get(name) or self._classes(old=is_old).written(
                (path, owner),
            )[1]
            found.append(written[-1].access if written else _ACCESS[0])

        before, after = found

        return (
            f"is now {after}"
            if _ACCESS.index(after) > _ACCESS.index(before)
            else None
        )

    def closed_calls(
        self,
        owner: DefinitionKey,
    ) -> tuple[Use, ...]:
        """Places that may not use a private or protected constructor.

        That is ``new``: of a protected one outside the class it is
        written in and those that extend it, of a private one outside
        the class. No class outside may extend one with a private one: of
        each, ``super()`` is given, or ``extends`` if it has none. Not
        seen: ``new`` in a class that is written inside a subclass.
        """

        return self._classes(old=False).closed_calls(owner)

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
        """With the type parameters of the class that is asked for."""

        place, items = self.written(owner)

        if place is None:
            return []

        own = "".join(
            item.other_types
            for item in self._definitions(owner)
            if item.kind == "class"
        )

        return [
            replace(item, other_types=own)
            for item in (signatures_of(items) if items else [Signature(())])
        ]

    def written(
        self,
        owner: DefinitionKey,
    ) -> tuple[DefinitionKey | None, list[Definition]]:
        """The class that has the constructor, and its definitions.

        None if that isn't known, and no definitions if none is written.
        """

        seen: set[DefinitionKey] = set()
        current: DefinitionKey | None = owner

        while current is not None and current not in seen:
            path, name = current
            file = self._files.get(path)
            facts = None if file is None else file.classes.get(name)

            if facts is None:
                return None, []

            if _WRITTEN in facts.members:
                return current, self._definitions(
                    (path, f"{name}{CONSTRUCTOR}"),
                )

            if not facts.has_base:
                return current, []

            seen.add(current)
            current = self._base(current)

        return None, []

    def _definitions(
        self,
        key: DefinitionKey,
    ) -> list[Definition]:
        return [
            item
            for item in self._files[key[0]].syntax.definitions
            if item.qualified_name == key[1]
        ]

    def closed_calls(
        self,
        owner: DefinitionKey,
    ) -> tuple[Use, ...]:
        place, items = self.written(owner)

        if place is None or not items or items[-1].access == "public":
            return ()

        is_private = items[-1].access == "private"
        calls = self.calls_of(owner)
        found = [
            use
            for use, has_new in calls.items()
            if has_new and not self._is_open_to(use, place, is_private)
        ]

        if is_private:
            found += [
                use
                for use in self._extending(owner, calls)
                if not self._is_within(use, place)
            ]

        return tuple(dict.fromkeys(found))

    def _is_open_to(
        self,
        use: Use,
        place: DefinitionKey,
        is_private: bool,
    ) -> bool:
        """Whether a use is in the class, or in one that extends it."""

        if is_private:
            return self._is_within(use, place)

        for name in self._files[use.path].classes:
            current: DefinitionKey | None = (use.path, name)

            if not self._is_within(use, (use.path, name)):
                continue

            seen: set[DefinitionKey] = set()

            while current is not None and current not in seen:
                if current == place:
                    return True

                seen.add(current)
                current = self._base(current)

        return False

    def _is_within(
        self,
        use: Use,
        owner: DefinitionKey,
    ) -> bool:
        """Whether a use is in a class, not in a namespace of its name."""

        return (
            use.path == owner[0]
            and f"{use.inside}.".startswith(f"{owner[1]}.")
            and any(
                item.line <= use.line <= item.end_line
                for item in self._definitions(owner)
                if item.kind == "class"
            )
        )

    def _extending(
        self,
        owner: DefinitionKey,
        calls: Iterable[Use],
    ) -> Iterator[Use]:
        """One place for each class that gets its constructor from here."""

        owners = self._inheriting(owner)
        first: dict[DefinitionKey, Use] = {}

        for use in calls:
            first.setdefault((use.path, use.inside), use)

        for path, file in self._files.items():
            for site in file.sites:
                # Only a class extends a value; others say types.
                if (
                    site.kind != "base"
                    or site.spaces != VALUE
                    or self._meant(path, site.term) not in owners
                ):
                    continue

                extends = Use(
                    (owner[0], f"{owner[1]}{CONSTRUCTOR}"),
                    path,
                    site.line,
                    site.end_line,
                    site.inside,
                    "base",
                )
                # Taken out, so a class around another counts apart.
                yield first.pop(
                    (path, f"{site.inside}{CONSTRUCTOR}"),
                    extends,
                )

    def calls_of(
        self,
        owner: DefinitionKey,
    ) -> dict[Use, bool]:
        """Each call, and whether it is ``new``, not only ``super()``."""

        owners = self._inheriting(owner)
        target = (owner[0], f"{owner[1]}{CONSTRUCTOR}")
        found: dict[Use, CallShape | None] = {}
        with_new: set[Use] = set()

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

                if site.builds:
                    with_new.add(use)

        return {
            use: use in with_new
            for use in sorted(
                (replace(use, call=call) for use, call in found.items()),
                key=lambda use: (is_test_path(use.path), use.path, use.line),
            )
        }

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

        return self._meant(path, term)

    def _meant(
        self,
        path: str,
        term: Term,
    ) -> DefinitionKey | None:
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
