"""What a change takes away from a file.

Standard library only: the commit hook loads this file.

Known limits:

- A name that ``from x import *`` may bring counts as still there. So does
  any name in a file that makes names when it runs, or that exports by
  ``module.exports``.
- A name that another file puts in (``module.x = 1``) is not seen.
"""

from collections.abc import Collection

from app.graph.syntax import Definition, FileSyntax, ImportsByName


def removed_definitions(
    old: FileSyntax,
    new: FileSyntax | None,
) -> tuple[Definition, ...]:
    """The definitions that other files can no longer use.

    ``new`` is None if the file is gone. Of a removed class only the class
    itself is given, not what is in it. Nothing is called removed if the
    new file is only partly read.
    """

    if new is not None and new.partly_read:
        return ()

    found: dict[str, Definition] = {}

    for item in old.definitions:
        name = item.qualified_name
        owner, _, _ = name.rpartition(".")

        if name in found:
            continue

        if owner:
            # If something else took the owner's place, or it is only
            # imported now, what it still has is not known. Nor is it of
            # an object that is made in another way now.
            is_removed = (
                _kind(new, name) is None
                and _kind(new, owner) == _kind(old, owner)
                and _shows_members(new, owner)
                and bool(_offered_as(old, owner.partition(".")[0]))
            )

        else:
            is_removed = bool(lost_names(old, new, item))

        if is_removed:
            found[name] = item

    return tuple(found.values())


def lost_names(
    old: FileSyntax,
    new: FileSyntax | None,
    definition: Definition,
) -> tuple[str, ...]:
    """The names a top-level definition can no longer be imported by.

    In Python that is its own name. In TypeScript it can be another one,
    ``default`` for one, or several.
    """

    return tuple(
        name
        for name in _offered_as(old, definition.qualified_name)
        if new is None or not offers(new, name)
    )


def dropped_names(
    old: FileSyntax,
    new: FileSyntax | None,
) -> frozenset[str]:
    """Names a file passed on from elsewhere and no longer offers.

    Whether that matters depends on the other files: it does only if one
    of them imports the name from here. ``*`` stands for all that an
    ``import *`` or ``export *`` brought, whose names this file does not
    show; ``offers`` says which of them it still has. A name that is also
    defined here, as under ``except ImportError``, is in both lists.
    """

    if new is not None and new.partly_read:
        return frozenset()

    imports = old.lookup.top_imports

    if old.language == "typescript":
        imports = ImportsByName(
            [ref for ref in imports.all if ref.is_reexport],
        )

    names = {
        *imports.named,
        *(
            exported
            for exported, local in old.exports
            if local not in old.lookup.definitions
        ),
    }
    stars = {(ref.module, ref.level) for ref in imports.stars}

    if new is not None:
        stars.difference_update(
            (ref.module, ref.level) for ref in new.imports if ref.name == "*"
        )

    if stars:
        names.add("*")

    return frozenset(
        name
        for name in names
        if new is None or not offers(new, name)
    )


def offers(
    syntax: FileSyntax,
    name: str,
) -> bool:
    """Whether other files can import this name from the file."""

    if name == "*":
        return False

    if syntax.language == "typescript":
        passed_on = syntax.lookup.passed_on

        return (
            syntax.has_unknown_names
            or name in syntax.lookup.exported
            or name in passed_on.named
            or (bool(passed_on.stars) and name != "default")
        )

    imports = syntax.lookup.top_imports

    return (
        makes(syntax, name)
        or name in imports.named
        or "__getattr__" in imports.named
        or (bool(imports.stars) and not name.startswith("_"))
    )


def makes(
    syntax: FileSyntax,
    name: str,
) -> bool:
    """Whether a Python file has a name that no import gives it.

    ``__getattr__`` answers for any name itself.
    """

    return syntax.has_unknown_names or any(
        item in syntax.other_names or item in syntax.lookup.definitions
        for item in (name, "__getattr__")
    )


def _kind(
    syntax: FileSyntax | None,
    name: str,
) -> str | None:
    """Of two definitions with one name, the later one counts."""

    found = None if syntax is None else syntax.lookup.definitions.get(name)

    return found[-1].kind if found else None


def _shows_members(
    syntax: FileSyntax | None,
    name: str,
) -> bool:
    """Whether an object of TypeScript has no member but those listed.

    What a class has from a base is for ``impact_removed`` to find out.
    """

    return syntax is not None and all(
        syntax.language == "python"
        or item.kind != "value"
        or item.shows_members
        for item in syntax.lookup.definitions.get(name, ())
    )


def _offered_as(
    syntax: FileSyntax,
    name: str,
) -> Collection[str]:
    if syntax.language == "python":
        return (name,)

    return syntax.lookup.exported_as.get(name, ())
