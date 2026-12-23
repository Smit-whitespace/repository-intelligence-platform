"""Find who uses which TypeScript or JavaScript definition.

``typescript_file`` says what each name stands for within its file, and
``typescript_joined`` follows it to the defining file. Where the trail is
lost there is no use: a wrong use is worse than a missed one. Standard
library only; ``tree-sitter`` is loaded when the first file is read.

Known limits:

- An object belongs to a class only if a type says so or it was built
  with ``new``: not if a function returned it. For an object that another
  file built and exports, the type has to be stated there, or the
  variable has to be a ``const``.
- Of the checks that tell more of an object's class, only ``instanceof``
  is known: the object's members are not followed after it.
- A static member and one of the objects have the same key if they have
  the same name, so each has the uses of both.
- The use of an interface's member is not followed to the classes that
  implement it, and ``this`` in an object is not followed. Neither are
  the members of an object before a ``...x`` in it.
- What ``module.exports``, ``export =`` and ``require()`` pass on is not
  known, but for ``import x = require("m")``.
- ``vi.mock("m")`` and ``jest.mock("m")`` are no uses.
"""

import time
from collections.abc import Mapping
from dataclasses import replace

from app.graph.resolver import Resolver
from app.graph.typescript_file import read_typescript_file
from app.graph.typescript_joined import JoinedNames, can_override
from app.graph.typescript_terms import Site, TypeScriptFile
from app.graph.uses import (
    CallShape,
    DefinitionKey,
    FoundUses,
    Language,
    Use,
)


def find_typescript_uses(
    files: Mapping[str, TypeScriptFile],
    resolver: Resolver,
    deadline: float | None = None,
) -> FoundUses:
    """Every use of the definitions in ``files``, by those files."""

    names = JoinedNames(files, resolver)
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
                for use in _add_uses(uses, names, path, site):
                    if shapes.setdefault(use, site.call) != site.call:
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

    for path, file in files.items():
        if _is_past(deadline):
            found.not_reached.add(path)

        else:
            _add_classes(names, path, file, found)

    return found


TYPESCRIPT = Language(
    suffixes=(
        ".ts",
        ".tsx",
        ".js",
        ".jsx",
        ".mts",
        ".cts",
        ".mjs",
        ".cjs",
    ),
    read=read_typescript_file,
    find_uses=find_typescript_uses,
)


def _is_past(
    deadline: float | None,
) -> bool:
    return deadline is not None and time.monotonic() > deadline


def _add_uses(
    uses: dict[Use, set[DefinitionKey] | None],
    names: JoinedNames,
    path: str,
    site: Site,
) -> list[Use]:
    """Note a use, and for a method the classes it was asked of.

    ``new`` is a use of the class and of its constructor.
    """

    meaning = names.meaning(path, site.term)
    target = meaning.value

    if not isinstance(target, tuple) or not names.is_one_of(
        target,
        site.spaces,
    ):
        return []

    use = _use(target, path, site)
    asked_of = uses.setdefault(use, None)

    if meaning.is_method:
        if asked_of is None:
            uses[use] = asked_of = set()

        if meaning.asked_of is not None:
            asked_of.add(meaning.asked_of)

    if site.builds:
        constructor = names.constructor(target)

        if constructor is not None:
            built = _use(constructor, path, site)
            uses.setdefault(built, None)

            return [use, built]

    return [use]


def _use(
    target: DefinitionKey,
    path: str,
    site: Site,
) -> Use:
    return Use(
        target,
        path,
        site.line,
        site.end_line,
        site.inside,
        site.kind,
        call=site.call,
    )


def _add_classes(
    names: JoinedNames,
    path: str,
    file: TypeScriptFile,
    found: FoundUses,
) -> None:
    """Note each class's base, and its methods that can be overrides."""

    for name, facts in file.classes.items():
        try:
            base = names.base((path, name))

        except RecursionError:
            found.partly_read.add(path)

            continue

        found.bases[path, name] = [] if base is None else [base]
        found.methods.update(
            (path, f"{name}.{member}")
            for (member, is_static), said in facts.members.items()
            if said.is_method and can_override(member, is_static)
        )
