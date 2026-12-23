"""Uses of a method through its base classes and its overrides.

A call through a base class may run any override, so it counts for all
of them. With many overrides those are far too many uses to store: they
are worked out for one definition or one file when asked. Standard
library only: the commit hook's ``--impact`` loads this file.
"""

from collections.abc import Iterable, Iterator, Mapping, Sequence

from app.graph.uses import DefinitionKey, FoundUses, Use


class Overrides:
    """Which methods may stand in for each other."""

    def __init__(
        self,
        results: Iterable[FoundUses],
    ) -> None:
        self._bases: dict[DefinitionKey, list[DefinitionKey]] = {}
        self._below: dict[DefinitionKey, list[DefinitionKey]] = {}
        self._methods: set[DefinitionKey] = set()
        self._asked_of: dict[Use, tuple[DefinitionKey, ...]] = {}

        for found in results:
            self._bases.update(found.bases)
            self._methods |= found.methods
            self._asked_of.update(found.asked_of)

        for owner, bases in self._bases.items():
            for base in bases:
                self._below.setdefault(base, []).append(owner)

    def related(
        self,
        method: DefinitionKey,
    ) -> tuple[DefinitionKey, ...]:
        """The methods this one overrides, and those that override it."""

        if method not in self._methods:
            return ()

        owner, name = _split(method)
        classes = _reached(owner, self._bases) | _reached(owner, self._below)

        return tuple(sorted(self._having(classes, name)))

    def uses_of(
        self,
        method: DefinitionKey,
        direct: Mapping[DefinitionKey, Sequence[Use]],
    ) -> Iterator[Use]:
        """Uses of a method by places that name one related to it."""

        if method not in self._methods:
            return

        owner, name = _split(method)
        above = _reached(owner, self._bases)

        for other in self._having(_reached(owner, self._below), name):
            for use in direct.get(other, ()):
                if use in self._asked_of:
                    yield _through(use, method, owner)

        for other in self._having(above, name):
            for use in direct.get(other, ()):
                # Not if the object can't belong to this class.
                if not above.isdisjoint(self._asked_of.get(use, ())):
                    yield _through(use, method, _split(other)[0])

    def uses_by(
        self,
        direct: Iterable[Use],
    ) -> Iterator[Use]:
        """The same, for all methods, by these places."""

        # Many places ask for the same method of the same class.
        known: dict[
            tuple[DefinitionKey, tuple[DefinitionKey, ...]],
            list[tuple[DefinitionKey, DefinitionKey]],
        ] = {}

        for use in direct:
            asked_of = self._asked_of.get(use)

            if asked_of is None:
                continue

            key = (use.target, asked_of)

            if key not in known:
                known[key] = self._reached_from(*key)

            for method, through in known[key]:
                yield _through(use, method, through)

    def _reached_from(
        self,
        method: DefinitionKey,
        asked_of: Iterable[DefinitionKey],
    ) -> list[tuple[DefinitionKey, DefinitionKey]]:
        """Each other method, and the class it is reached through."""

        owner, name = _split(method)
        below = {
            item
            for asked in asked_of
            for item in _reached(asked, self._below)
        }

        return [
            *(
                (other, _split(other)[0])
                for other in self._having(_reached(owner, self._bases), name)
            ),
            *((other, owner) for other in self._having(below, name)),
        ]

    def _having(
        self,
        classes: Iterable[DefinitionKey],
        name: str,
    ) -> list[DefinitionKey]:
        """The methods of this name that these classes have."""

        return [
            method
            for path, owner in classes
            if (method := (path, f"{owner}.{name}")) in self._methods
        ]


def _split(
    method: DefinitionKey,
) -> tuple[DefinitionKey, str]:
    """The class of a method, and the method's own name."""

    owner, _, name = method[1].rpartition(".")

    return (method[0], owner), name


def _reached(
    start: DefinitionKey,
    links: Mapping[DefinitionKey, Sequence[DefinitionKey]],
) -> set[DefinitionKey]:
    """Every class above or below one, without itself."""

    found = {start}
    waiting = [start]

    while waiting:
        for item in links.get(waiting.pop(), ()):
            if item not in found:
                found.add(item)
                waiting.append(item)

    found.remove(start)

    return found


def _through(
    use: Use,
    method: DefinitionKey,
    through: DefinitionKey,
) -> Use:
    return Use(
        method,
        use.path,
        use.line,
        use.end_line,
        use.inside,
        use.kind,
        through[1],
        use.call,
    )
