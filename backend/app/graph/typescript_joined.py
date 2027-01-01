"""What the names in TypeScript files mean, across all files."""

from collections.abc import Collection, Iterator, Mapping
from dataclasses import dataclass

from app.graph.resolver import Resolver
from app.graph.syntax import FileSyntax, ImportRef
from app.graph.typescript_scopes import EVERY, Space
from app.graph.typescript_terms import (
    Above,
    ClassFacts,
    Imported,
    InstanceOf,
    Own,
    Term,
    TypeScriptFile,
)
from app.graph.uses import DefinitionKey


@dataclass(frozen=True, slots=True)
class Module:
    path: str


@dataclass(frozen=True, slots=True)
class Instance:
    of: DefinitionKey
    is_exact: bool


# A definition, a whole module, or an object of a class.
Value = DefinitionKey | Module | Instance


@dataclass(frozen=True, slots=True)
class Meaning:
    value: Value | None = None
    # A method that a class below may replace.
    is_method: bool = False
    # The class such a method was asked of; None if the object can't
    # belong to a class below it.
    asked_of: DefinitionKey | None = None


_UNKNOWN = Meaning()


class _Exports:
    """Where modules are, and what they export."""

    def __init__(
        self,
        files: Mapping[str, TypeScriptFile],
        resolver: Resolver,
    ) -> None:
        self._files = files
        self._resolver = resolver
        self._modules: dict[tuple[str, str], str | None] = {}
        self._known: dict[tuple[str, str], Value | None] = {}
        # For each file with ``export *``: where it leads, and the names
        # behind it with the files that have them.
        self._targets: dict[str, frozenset[str]] = {}
        self._starred: dict[str, dict[str, list[str]]] = {}

    def module(
        self,
        path: str,
        module: str,
    ) -> str | None:
        """The file that a module's name leads to."""

        key = (path, module)

        if key not in self._modules:
            asked = FileSyntax(
                path=path,
                language="typescript",
                definitions=(),
                imports=(ImportRef(module, 0, None, None, 1, 1),),
                module_uses=(),
            )
            edges = self._resolver.resolve(asked).edges
            self._modules[key] = edges[0].target if edges else None

        return self._modules[key]

    def exported(
        self,
        path: str,
        name: str,
    ) -> Value | None:
        """What a file exports under a name, through any re-exports."""

        if (path, name) not in self._known:
            self._known[path, name] = self._follow(path, name)

        return self._known[path, name]

    def _follow(
        self,
        path: str,
        name: str,
    ) -> Value | None:
        found: set[Value] = set()
        seen: set[tuple[str, str]] = set()
        waiting = [(path, name)]

        while waiting:
            place = waiting.pop()
            here, wanted = place
            file = self._files.get(here)

            if place in seen or file is None:
                continue

            seen.add(place)
            term = file.exports.get(wanted)

            if term is None:
                waiting.extend(
                    (file_with_it, wanted)
                    for file_with_it in self._behind_stars(here, wanted)
                )

            elif isinstance(term.start, Own):
                found.add((here, term.start.name))

            elif isinstance(term.start, Imported):
                target = self.module(here, term.start.module)

                if target is None:
                    continue

                if term.start.name is None:
                    found.add(Module(target))

                else:
                    waiting.append((target, term.start.name))

        # Two files give ``export *`` the same name: neither counts.
        return found.pop() if len(found) == 1 else None

    def _behind_stars(
        self,
        path: str,
        name: str,
    ) -> list[str]:
        """The files whose own export ``export *`` passes on by a name."""

        if name == "default":
            # ``export *`` leaves it out.
            return []

        if path not in self._starred:
            self._starred[path] = self._all_behind_stars(path)

        found = self._starred[path].get(name, [])

        if len(found) < 2 or self._star_targets(path).issuperset(found):
            return found

        # One of them may hide another that is behind it.
        return [
            other
            for other in self._reached(path, hidden_behind=set(found))
            if other in found
        ]

    def _all_behind_stars(
        self,
        path: str,
    ) -> dict[str, list[str]]:
        """The same for every name, so that a file is read through once."""

        found: dict[str, list[str]] = {}

        for other in self._reached(path):
            file = self._files.get(other)

            for name in () if file is None else file.exports:
                found.setdefault(name, []).append(other)

        return found

    def _reached(
        self,
        path: str,
        hidden_behind: Collection[str] = (),
    ) -> list[str]:
        """The files that ``export *`` leads to, one after the other."""

        # A dict keeps the order.
        seen = {path: None}
        waiting = [path]

        while waiting:
            here = waiting.pop()

            if here in hidden_behind:
                continue

            for target in self._star_targets(here):
                if target not in seen:
                    seen[target] = None
                    waiting.append(target)

        del seen[path]

        return list(seen)

    def _star_targets(
        self,
        path: str,
    ) -> frozenset[str]:
        if path not in self._targets:
            file = self._files.get(path)
            found = [
                self.module(path, module)
                for module in (() if file is None else file.stars)
            ]
            self._targets[path] = frozenset(
                target for target in found if target is not None
            )

        return self._targets[path]


class JoinedNames:
    """Follows terms through the files of a project."""

    def __init__(
        self,
        files: Mapping[str, TypeScriptFile],
        resolver: Resolver,
    ) -> None:
        self._files = files
        self._exports = _Exports(files, resolver)

        self.definitions: set[DefinitionKey] = set()
        self._classes: set[DefinitionKey] = set()

        for path, file in files.items():
            for item in file.syntax.definitions:
                self.definitions.add((path, item.qualified_name))

                if item.kind == "class":
                    self._classes.add((path, item.qualified_name))

        self._replaced = {
            (path, name)
            for path, file in files.items()
            for name in file.replaced
        }

        # Answers that are asked for again and again.
        self._bases: dict[DefinitionKey, DefinitionKey | None] = {}
        self._meanings: dict[tuple[str, Term], Meaning] = {}

    def is_one_of(
        self,
        key: DefinitionKey,
        spaces: Collection[Space],
    ) -> bool:
        """Whether this is a definition, and a type if a type is asked for."""

        if key not in self.definitions:
            return False

        filled = self._files[key[0]].spaces.get(key[1], EVERY)

        return any(space in filled for space in spaces)

    def meaning(
        self,
        path: str,
        term: Term,
    ) -> Meaning:
        """What the file ``path`` means by a term."""

        key = (path, term)

        if key not in self._meanings:
            self._meanings[key] = self._explain(path, term)

        return self._meanings[key]

    def _explain(
        self,
        path: str,
        term: Term,
    ) -> Meaning:
        members = term.members

        if isinstance(term.start, Above):
            base = self.base((path, term.start.class_name))

            if base is None:
                return _UNKNOWN

            meaning = self._class_member(
                base,
                members[0],
                is_static=term.start.is_static,
            )
            members = members[1:]

        else:
            meaning = Meaning(self._value(path, term.start))

        for name in members:
            if meaning.value is None:
                return _UNKNOWN

            meaning = self._member(path, meaning.value, name)

        return meaning

    def _value(
        self,
        path: str,
        start: Own | Imported | InstanceOf,
    ) -> Value | None:
        if isinstance(start, Own):
            return path, start.name

        if isinstance(start, InstanceOf):
            owner = self._class(path, start.of)

            if owner is None or not self.is_one_of(owner, (start.named_as,)):
                return None

            return Instance(owner, start.is_exact)

        target = self._exports.module(path, start.module)

        if target is None:
            return None

        if start.name is None:
            return Module(target)

        return self._exports.exported(target, start.name)

    def _class(
        self,
        path: str,
        term: Term,
    ) -> DefinitionKey | None:
        """The class that a term names, if it is one."""

        value = self.meaning(path, term).value

        if isinstance(value, tuple) and self._facts(value) is not None:
            return value

        return None

    def _facts(
        self,
        owner: DefinitionKey,
    ) -> ClassFacts | None:
        file = self._files.get(owner[0])

        return None if file is None else file.classes.get(owner[1])

    def _member(
        self,
        path: str,
        value: Value,
        name: str,
    ) -> Meaning:
        """``value.name``, as the file ``path`` writes it."""

        if isinstance(value, Module):
            return Meaning(self._exports.exported(value.path, name))

        if isinstance(value, Instance):
            if name == "constructor":
                # The property, which is the class. Only ``new`` and
                # ``super()`` lead to the constructor that is written.
                return _UNKNOWN

            return self._class_member(
                value.of,
                name,
                asked_of=None if value.is_exact else value.of,
            )

        if value in self._classes:
            return self._class_member(value, name, is_static=True)

        key = (value[0], f"{value[1]}.{name}")

        if key in self.definitions and key not in self._replaced:
            return Meaning(key)

        file = self._files.get(value[0])
        held = None if file is None else file.values.get(value[1])

        if file is None or held is None:
            return _UNKNOWN

        # What another file sees in a ``let`` or ``var`` may be a later
        # object, unlike the one it was built with.
        if (
            held.is_exact
            and path != value[0]
            and value[1] not in file.constants
        ):
            return _UNKNOWN

        instance = self._value(value[0], held)

        if instance is None:
            return _UNKNOWN

        return self._member(path, instance, name)

    def _class_member(
        self,
        owner: DefinitionKey,
        name: str,
        *,
        is_static: bool = False,
        asked_of: DefinitionKey | None = None,
    ) -> Meaning:
        """A member of a class, or the one it inherits."""

        for item, facts in self._with_bases(owner):
            member = facts.members.get((name, is_static))

            if member is None:
                continue

            if member.is_method:
                return Meaning(
                    (item[0], f"{item[1]}.{name}"),
                    is_method=can_override(name, is_static),
                    asked_of=asked_of,
                )

            if member.holds is None:
                return _UNKNOWN

            return Meaning(self._value(item[0], member.holds))

        return _UNKNOWN

    def _with_bases(
        self,
        owner: DefinitionKey,
    ) -> Iterator[tuple[DefinitionKey, ClassFacts]]:
        seen: set[DefinitionKey] = set()
        current: DefinitionKey | None = owner

        while current is not None and current not in seen:
            facts = self._facts(current)

            if facts is None:
                return

            yield current, facts

            seen.add(current)
            current = self.base(current)

    def base(
        self,
        owner: DefinitionKey,
    ) -> DefinitionKey | None:
        """The class that a class extends, if it is in the project."""

        if owner not in self._bases:
            # Ends a class that is its own base.
            self._bases[owner] = None
            facts = self._facts(owner)

            if facts is not None and facts.base is not None:
                self._bases[owner] = self._class(owner[0], facts.base)

        return self._bases[owner]

    def constructor(
        self,
        owner: DefinitionKey,
    ) -> DefinitionKey | None:
        """The constructor ``new`` runs, if one is written."""

        value = self._class_member(owner, "constructor").value

        return value if isinstance(value, tuple) else None


def can_override(
    member: str,
    is_static: bool,
) -> bool:
    """Whether a method of this name can replace one of a base class."""

    return not (
        is_static or member == "constructor" or member.startswith("#")
    )
