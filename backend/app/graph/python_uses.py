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
from dataclasses import replace

from app.graph.python_classes import has_method
from app.graph.python_names import Names
from app.graph.python_terms import (
    ClassFacts,
    FunctionFacts,
    Member,
    PythonFile,
    Site,
)
from app.graph.python_types import outside_name
from app.graph.python_values import ClassObject, Function, Meaning, Module
from app.graph.python_walk import read_python_file
from app.graph.resolver import Resolver
from app.graph.uses import (
    CallShape,
    DefinitionKey,
    FoundUses,
    Language,
    Use,
)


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
    # Calls on the same lines are one use, with what all of them give.
    shapes: dict[Use, CallShape | None] = {}

    for path, file in files.items():
        for site in file.sites:
            if _is_past(deadline):
                found.not_reached.add(path)

                break

            try:
                for meaning, shape in _meanings_at(names, site):
                    if meaning.target not in definitions:
                        continue

                    use = _add_use(uses, meaning, path, site, shape)

                    if shapes.setdefault(use, shape) != shape:
                        shapes[use] = None

            except RecursionError:
                found.partly_read.add(path)

    found.uses.extend(
        replace(use, call=None) if use.call and shapes[use] is None else use
        for use in uses
    )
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
    names: Names,
    site: Site,
) -> Iterator[tuple[Meaning, CallShape | None]]:
    """The definitions that one place names, and what a call gives them."""

    meaning = names.meaning(site.term)
    value = meaning.value

    if site.kind != "call":
        yield meaning, None

        return

    if not isinstance(value, ClassObject):
        yield (
            meaning,
            _given(names, site, value.facts)
            if isinstance(value, Function)
            else None,
        )

        return

    called = value.of
    shape = None if called.is_remade else site.call

    yield meaning, shape
    yield Meaning(target=_key(called)), shape
    yield Meaning(target=names.class_member(called, "__init__").target), shape


def _given(
    names: Names,
    site: Site,
    function: FunctionFacts,
) -> CallShape | None:
    """What a call gives to the parameters written in a function.

    None if that is not sure. The object a method belongs to is not one
    of its parameters, but ``Service.chat(service, x)`` gives it.
    """

    shape = site.call

    if shape is None or not all(map(names.keeps, function.decorators)):
        return None

    is_method = "." in function.qualified_name

    if not isinstance(site.term, Member):
        return None if is_method else shape

    owner = names.meaning(site.term.owner).value

    if isinstance(owner, Module):
        return shape

    if not is_method:
        # Put in a class or an object: it may be given that as well.
        return None

    gives_object = site.term.name == "__new__" or (
        isinstance(owner, ClassObject)
        and {"classmethod", "staticmethod"}.isdisjoint(
            name for name in map(outside_name, function.decorators) if name
        )
    )

    if not gives_object or shape.has_star:
        return shape

    return (
        replace(shape, positional=shape.positional - 1)
        if shape.positional
        else None
    )


def _add_use(
    uses: dict[Use, set[DefinitionKey] | None],
    meaning: Meaning,
    path: str,
    site: Site,
    shape: CallShape | None,
) -> Use:
    """Note a use, and for a method the classes it was asked of."""

    use = Use(
        meaning.target or ("", ""),
        path,
        site.line,
        site.end_line,
        site.inside,
        site.kind,
        call=shape,
    )
    asked_of = uses.setdefault(use, None)

    if meaning.owner is None:
        return use

    if asked_of is None:
        uses[use] = asked_of = set()

    if meaning.asked_of is not None:
        asked_of.add(_key(meaning.asked_of))

    return use


def _add_class(
    names: Names,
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
