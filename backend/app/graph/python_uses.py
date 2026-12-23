"""Find who uses which Python definition.

``python_walk`` says what each name stands for within its file. This
file joins those answers: it follows imports to the defining file,
methods through the types the code states, and base classes. Where the
code does not say, or says two different things, there is no use: a
wrong use is worse than a missed one. Standard library only.

A limit: a class that satisfies a ``Protocol`` without inheriting it
gets no uses through that protocol.
"""

import time
from collections.abc import Iterator, Mapping

from app.graph.python_classes import has_method
from app.graph.python_names import Names
from app.graph.python_terms import ClassFacts, PythonFile, Site, Term
from app.graph.python_values import ClassObject, Meaning
from app.graph.python_walk import read_python_file
from app.graph.resolver import Resolver
from app.graph.uses import DefinitionKey, FoundUses, Language, Use, UseKind


def find_python_uses(
    files: Mapping[str, PythonFile],
    resolver: Resolver,
    deadline: float | None = None,
) -> FoundUses:
    """Every use of the definitions in ``files``, by those files."""

    names = Names(
        files,
        resolver,
    )
    definitions = {
        (path, item.qualified_name)
        for path, file in files.items()
        for item in file.syntax.definitions
    }
    found = FoundUses()
    uses: dict[Use, set[DefinitionKey] | None] = {}

    for path, file in files.items():
        for site in file.sites:
            if _is_past(deadline):
                found.not_reached.add(path)

                break

            try:
                for meaning in _meanings_at(names, site.term, site.kind):
                    if meaning.target in definitions:
                        _add_use(uses, meaning, path, site)

            except RecursionError:
                found.partly_read.add(path)

    found.uses.extend(uses)
    found.asked_of.update(
        (use, tuple(sorted(classes)))
        for use, classes in uses.items()
        if classes is not None
    )

    for owner in names.classes:
        if _is_past(deadline):
            found.not_reached.add(owner.path)

        else:
            _add_class(names, owner, definitions, found)

    return found

PYTHON = Language(
    suffixes=(".py",),
    read=read_python_file,
    find_uses=find_python_uses,
)


def _is_past(
    deadline: float | None,
) -> bool:
    return deadline is not None and time.monotonic() > deadline


def _meanings_at(
    names: "Names",
    term: Term,
    kind: UseKind,
) -> Iterator["Meaning"]:
    """The definitions that one place in the code names."""

    meaning = names.meaning(term)

    yield meaning

    if kind == "call" and isinstance(meaning.value, ClassObject):
        called = meaning.value.of

        yield Meaning(target=_key(called))
        yield Meaning(target=names.class_member(called, "__init__").target)


def _add_use(
    uses: dict[Use, set[DefinitionKey] | None],
    meaning: "Meaning",
    path: str,
    site: Site,
) -> None:
    """Note a use, and for a method the classes it was asked of."""

    if meaning.target is None:
        return

    use = Use(
        meaning.target,
        path,
        site.line,
        site.end_line,
        site.inside,
        site.kind,
    )
    asked_of = uses.setdefault(use, None)

    if meaning.owner is None:
        return

    if asked_of is None:
        uses[use] = asked_of = set()

    if meaning.asked_of is not None:
        asked_of.add(_key(meaning.asked_of))


def _add_class(
    names: "Names",
    owner: ClassFacts,
    definitions: set[DefinitionKey],
    found: FoundUses,
) -> None:
    """Note a class's bases, and its methods that can be overrides."""

    bases = found.bases.setdefault(_key(owner), [])

    try:
        bases.extend(_key(base) for base in names.direct_bases(owner))

    except RecursionError:
        found.partly_read.add(owner.path)

    found.methods.update(
        method
        for name in owner.members
        if has_method(owner, name)
        and (method := (owner.path, f"{owner.qualified_name}.{name}"))
        in definitions
    )


def _key(
    owner: ClassFacts,
) -> DefinitionKey:
    return owner.path, owner.qualified_name
