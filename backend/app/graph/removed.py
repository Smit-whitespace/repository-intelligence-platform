"""What a change takes away from a file.

Standard library only: the commit hook loads this file.

Known limits:

- A name that ``from x import *`` may bring counts as still there.
- A name that only a ``for`` or ``with`` statement binds is not seen.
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
        if new is None or not _offers(new, name)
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


def _offers(
    syntax: FileSyntax,
    name: str,
) -> bool:
    """Whether other files can import this name from the file."""

    if syntax.language == "typescript":
        return any(name == exported for exported, _ in syntax.exports) or any(
            _passes_on(ref, name) for ref in syntax.imports if ref.is_reexport
        )

    return any(
        item.qualified_name in {name, "__getattr__"}
        for item in syntax.definitions
    ) or any(
        _binds(ref, name) and not _is_inside_a_definition(syntax, ref)
        for ref in syntax.imports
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

    return (ref.alias or ref.name or ref.module.partition(".")[0]) == name


def _is_inside_a_definition(
    syntax: FileSyntax,
    ref: ImportRef,
) -> bool:
    """An import in a function gives the file no name."""

    return any(
        item.line <= ref.line <= item.end_line
        for item in syntax.definitions
        if item.kind != "value"
    )
