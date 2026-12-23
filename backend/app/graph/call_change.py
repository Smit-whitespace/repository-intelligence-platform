"""How a new signature breaks the calls written for the old one.

Standard library only.

A limit: the readers don't say which Python parameters are positional
only, so a new name for one of those counts as a change.
"""

from collections.abc import Sequence
from dataclasses import replace
from typing import Literal

from app.graph.syntax import Parameter

Parameters = tuple[Parameter, ...]


def call_change(
    old: Parameters,
    new: Parameters,
) -> str | None:
    """What a caller has to know, or None if every old call still fits.

    Only the first thing that applies is told. A call that can be seen to
    fit the new signature is not told apart from the others.
    """

    return (
        _renamed(old, new)
        or _required(old, new)
        or _missing(old, new)
        or _moved(old, new)
    )


def change_for_callers(
    old: Parameters,
    new: Parameters,
    language: Literal["python", "typescript"],
) -> str | None:
    """``call_change``, by what a caller in this language can see.

    A TypeScript caller never writes a parameter's name, so a new name in
    the same place is no change, and ``...rest`` takes all that follows.
    """

    if language == "python":
        return call_change(old, new)

    names = {item.name for item in new}
    old_names = {item.name for item in old}
    rest = next(
        (index for index, item in enumerate(new) if item.kind == "args"),
        None,
    )
    seen = tuple(
        replace(item, name=new[index].name)
        if index < len(new)
        and new[index].kind == item.kind
        and item.name not in names
        and new[index].name not in old_names
        else item
        for index, item in enumerate(old)
        if rest is None or index < rest or item.kind == "args"
    )
    change = call_change(seen, new)

    return None if change is None else change.replace('"*', '"...')


def _named(
    parameters: Parameters,
) -> dict[str, Parameter]:
    """Those with a name that a caller can use."""

    return {
        item.name: item
        for item in parameters
        if item.kind in {"positional", "keyword"}
    }


def _has(
    parameters: Parameters,
    kind: str,
) -> bool:
    return any(item.kind == kind for item in parameters)


def _renamed(
    old: Parameters,
    new: Parameters,
) -> str | None:
    """One name that changed while everything else stayed."""

    if len(old) != len(new):
        return None

    changed = [
        (before, after)
        for before, after in zip(old, new, strict=True)
        if before.name != after.name
        and before.kind in {"positional", "keyword"}
    ]

    if len(changed) != 1:
        return None

    [(before, after)] = changed

    if (
        before.kind != after.kind
        or after.name in _named(old)
        or (after.required and not before.required)
    ):
        return None

    return f'"{before.name}" is now called "{after.name}"'


def _required(
    old: Parameters,
    new: Parameters,
) -> str | None:
    before = _named(old)

    for name, item in _named(new).items():
        if item.required and (
            name not in before or not before[name].required
        ):
            return f'now requires "{name}"'

    return None


def _missing(
    old: Parameters,
    new: Parameters,
) -> str | None:
    after = _named(new)
    has_args = _has(new, "args")
    has_kwargs = _has(new, "kwargs")

    for item in old:
        if item.kind == "args":
            if not has_args:
                return f'no longer takes "*{item.name}"'

        elif item.kind == "kwargs":
            if not has_kwargs:
                return f'no longer takes "**{item.name}"'

        elif item.name not in after and not (
            # Still taken, by name and, where that was possible, by place.
            has_kwargs and (has_args or item.kind == "keyword")
        ):
            return f'no longer takes "{item.name}"'

    return None


def _moved(
    old: Parameters,
    new: Parameters,
) -> str | None:
    before = _places(old)
    after = _places(new)

    if any(after.get(name, place) != place for name, place in before.items()):
        return "takes its arguments in a different order"

    named = _named(new)

    for item in old:
        if (
            item.kind == "positional"
            and item.name in named
            and named[item.name].kind == "keyword"
        ):
            return f'"{item.name}" must now be named'

    return None


def _places(
    parameters: Sequence[Parameter],
) -> dict[str, int]:
    """Where each value given without a name goes."""

    places = [
        "*" if item.kind == "args" else item.name
        for item in parameters
        if item.kind in {"positional", "args"}
    ]

    return {name: place for place, name in enumerate(places)}
