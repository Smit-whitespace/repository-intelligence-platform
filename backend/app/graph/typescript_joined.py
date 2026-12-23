"""What the names in TypeScript files mean, across all files."""

from collections.abc import Iterator, Mapping
from dataclasses import dataclass

from app.graph.resolver import Resolver
from app.graph.syntax import FileSyntax, ImportRef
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
                # ``export *`` leaves out the default export.
                for module in file.stars if wanted != "default" else ():
                    target = self.module(here, module)

                    if target is not None:
                        waiting.append((target, wanted))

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

        # Answers that are asked for again and again.
        self._bases: dict[DefinitionKey, DefinitionKey | None] = {}
        self._meanings: dict[tuple[str, Term], Meaning] = {}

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

            return None if owner is None else Instance(owner, start.is_exact)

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
            return self._class_member(
                value.of,
                name,
                asked_of=None if value.is_exact else value.of,
            )

        if value in self._classes:
            return self._class_member(value, name, is_static=True)

        key = (value[0], f"{value[1]}.{name}")

        if key in self.definitions:
            return Meaning(key)

        file = self._files.get(value[0])
        held = None if file is None else file.values.get(value[1])

        # For what another file built, its type has to be stated there.
        if held is None or (held.is_exact and path != value[0]):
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
