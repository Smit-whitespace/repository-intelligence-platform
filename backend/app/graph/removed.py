"""What a change takes away from a file.

Standard library only: the commit hook loads this file.

Known limits:

- A name that ``from x import *`` may bring counts as still there. So does
  any name in a file that makes names when it runs, or that exports by
  ``module.exports``.
- A name that another file puts in (``module.x = 1``) is not seen.
"""

from app.graph.syntax import Definition, FileSyntax, ImportRef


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

    kinds = _kinds(old)
    kept = {} if new is None else _kinds(new)
    found: dict[str, Definition] = {}

    for item in old.definitions:
        name = item.qualified_name
        owner, _, _ = name.rpartition(".")

        if name in found:
            continue

        if owner:
            # If something else took the owner's place, or it is only
            # imported now, what it still has is not known.
            is_removed = (
                name not in kept
                and kept.get(owner) == kinds.get(owner)
                and _is_offered(old, owner.partition(".")[0])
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

    kinds = _kinds(old)
    names: set[str] = set()

    for ref in old.imports:
        if old.language == "typescript" and not ref.is_reexport:
            continue

        if is_inside_a_definition(old, ref):
            continue

        if ref.name == "*" and ref.alias is None:
            if new is None or not any(
                (item.name, item.module, item.level)
                == ("*", ref.module, ref.level)
                for item in new.imports
            ):
                names.add("*")

        else:
            names.add(bound_name(ref))

    names.update(
        exported for exported, local in old.exports if local not in kinds
    )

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

    if syntax.has_unknown_names:
        return True

    if syntax.language == "typescript":
        return any(name == exported for exported, _ in syntax.exports) or any(
            _passes_on(ref, name) for ref in syntax.imports if ref.is_reexport
        )

    # ``__getattr__`` answers for any name itself.
    names = {name, "__getattr__"}

    return (
        not names.isdisjoint(syntax.other_names)
        or any(item.qualified_name in names for item in syntax.definitions)
        or any(
            any(_binds(ref, item) for item in names)
            and not is_inside_a_definition(syntax, ref)
            for ref in syntax.imports
        )
    )


def _kinds(
    syntax: FileSyntax,
) -> dict[str, str]:
    return {item.qualified_name: item.kind for item in syntax.definitions}


def _is_offered(
    syntax: FileSyntax,
    name: str,
) -> bool:
    return bool(_offered_as(syntax, name))


def _offered_as(
    syntax: FileSyntax,
    name: str,
) -> tuple[str, ...]:
    if syntax.language == "python":
        return (name,)

    return tuple(
        exported for exported, local in syntax.exports if local == name
    )


def _passes_on(
    ref: ImportRef,
    name: str,
) -> bool:
    if ref.name == "*" and ref.alias is None:
        return name != "default"

    return (ref.alias or ref.name) == name


def _binds(
    ref: ImportRef,
    name: str,
) -> bool:
    if ref.name == "*":
        return not name.startswith("_")

    return bound_name(ref) == name


def bound_name(
    ref: ImportRef,
) -> str:
    return ref.alias or ref.name or ref.module.partition(".")[0]


def is_inside_a_definition(
    syntax: FileSyntax,
    ref: ImportRef,
) -> bool:
    """An import in a function gives the file no name."""

    return any(
        item.line <= ref.line <= item.end_line
        for item in syntax.definitions
        if item.kind != "value"
    )
