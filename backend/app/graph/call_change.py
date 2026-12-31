"""How a new signature breaks the calls written for the old one.

Standard library only.
"""

from collections.abc import Sequence
from dataclasses import replace
from typing import Literal

from app.graph.syntax import Parameter
from app.graph.uses import CallShape

Parameters = tuple[Parameter, ...]

_REST = "*"
"""Where values go that no parameter is named for."""


def call_change(
    old: Parameters,
    new: Parameters,
    *,
    is_override: bool = False,
) -> str | None:
    """What a caller has to know, or None if every old call still fits.

    Only the first thing that applies is told. ``call_fits`` says whether
    one call is all right as it is. A new name with another type as well
    is another parameter, but not in an override, which may state its
    types in its own words.
    """

    by_type = not is_override
    old = _with_new_names(old, new, every=False, by_type=by_type)

    return (
        _renamed(old, new, by_type=by_type)
        or _required(old, new)
        or _missing(old, new)
        or (_replaced_rest(old, new) if by_type else None)
        or _moved(old, new)
    )


def change_for_callers(
    old: Parameters,
    new: Parameters,
    language: Literal["python", "typescript"],
    *,
    is_override: bool = False,
) -> str | None:
    """``call_change``, by what a caller in this language can see.

    A TypeScript caller never writes a parameter's name, so a new name in
    the same place is no change, and ``...rest`` takes all that follows.
    With another type as well it is another parameter, as in Python.
    """

    if language == "python":
        return call_change(old, new, is_override=is_override)

    rest = next(
        (index for index, item in enumerate(new) if item.kind == "args"),
        None,
    )
    seen = tuple(
        item
        for index, item in enumerate(
            _with_new_names(old, new, every=True, by_type=not is_override),
        )
        if rest is None or index < rest or item.kind == "args"
    )
    # A new name alone is never told: no caller writes it.
    change = (
        _required(seen, new)
        or _missing(seen, new)
        or (None if is_override else _replaced_rest(old, new))
        or _moved(seen, new)
    )

    return None if change is None else change.replace('"*', '"...')


def call_fits(
    shape: CallShape | None,
    old: Parameters,
    new: Parameters,
) -> bool:
    """Whether a call surely means the same under the new signature.

    Each value has to go where it went before, and nothing required may
    be left out. False if that can't be seen, as with ``*`` and ``**``,
    or when another parameter is in the place of an old one.
    """

    if shape is None or shape.has_star or shape.has_double_star:
        return False

    after = _bound(shape, new)

    if after is None:
        return False

    old = _with_new_names(old, new, every=False, by_type=True)
    before = _bound(shape, old) or {}
    is_new_name_only = _renamed(old, new, by_type=True) is not None
    is_rest_replaced = _replaced_rest(old, new) is not None

    for argument, name in after.items():
        known = before.get(argument, name)

        if is_rest_replaced and name == _REST and isinstance(argument, int):
            return False

        if known == name:
            continue

        # Given by its place, and all else about the parameters stayed.
        if (
            isinstance(argument, str)
            or _REST in {known, name}
            or not is_new_name_only
        ):
            return False

    return all(
        name in after.values()
        for name, item in _named(new).items()
        if item.required
    )


def call_fits_by_place(
    shape: CallShape | None,
    old: Parameters,
    new: Parameters,
) -> bool:
    """``call_fits`` for a language in which callers write no names.

    A value fits if its place has the same name and type as before, or a
    new name as the only change. False if that can't be seen, as with
    ``...values`` or ``{ a, b }``, whose parts a caller has to know.
    """

    if (
        shape is None
        or shape.has_star
        or any(item.required for item in new[shape.positional :])
    ):
        return False

    is_new_name_only = _only_names_changed(old, new)
    # All that come later go where the last one goes.
    count = min(shape.positional, max(len(old), len(new)) + 1)

    for index in range(count):
        before, after = _at(old, index), _at(new, index)

        if before is None or after is None:
            return False

        is_same_name = before.name == after.name or before.kind == "args"

        if (
            before.kind != after.kind
            or before.stated_type != after.stated_type
            or not (is_same_name or is_new_name_only)
            or before.name.startswith("{")
            or after.name.startswith("{")
        ):
            return False

    return True


def taken_by_rest(
    old: Parameters,
    new: Parameters,
) -> str | None:
    """Whether ``...rest`` takes values that had their own parameter."""

    for index, item in enumerate(new):
        if (
            item.kind == "args"
            and index < len(old)
            and old[index].kind == "positional"
        ):
            return f'"...{item.name}" now takes "{old[index].name}"'

    return None


def same_types(
    old: Parameters,
    new: Parameters,
) -> bool:
    """Whether each place states the type it had."""

    return all(
        (after := _at(new, index)) is not None
        and before.stated_type == after.stated_type
        for index, before in enumerate(old)
    )


def _states_another_type(
    old: Parameter,
    new: Parameter,
) -> bool:
    """Whether both state a type, not only a default, and not the same."""

    return (
        old.stated_type != new.stated_type
        and old.stated_type.startswith(":")
        and new.stated_type.startswith(":")
    )


def _replaced_rest(
    old: Parameters,
    new: Parameters,
) -> str | None:
    """Another ``*rest`` in the place of the old one."""

    for before, after in zip(old, new, strict=False):
        if (
            before.kind == after.kind == "args"
            and before.name != after.name
            and _states_another_type(before, after)
        ):
            return f'no longer takes "*{before.name}"'

    return None


def _only_names_changed(
    old: Parameters,
    new: Parameters,
) -> bool:
    """Whether the names that changed are all new ones."""

    names = {item.name for item in old} & {item.name for item in new}

    return len(old) == len(new) and all(
        replace(before, name=after.name) == after
        and before.stated_type == after.stated_type
        and (
            before.name == after.name
            or names.isdisjoint((before.name, after.name))
        )
        for before, after in zip(old, new, strict=True)
    )


def _at(
    parameters: Parameters,
    index: int,
) -> Parameter | None:
    """The parameter that takes the value in this place."""

    if index < len(parameters):
        return parameters[index]

    if parameters and parameters[-1].kind == "args":
        return parameters[-1]

    return None


def _bound(
    shape: CallShape,
    parameters: Parameters,
) -> dict[int | str, str] | None:
    """The parameter each value of a call goes to; None if one has none."""

    places = [item for item in parameters if item.kind == "positional"]
    named = _named(parameters)
    found: dict[int | str, str] = {}

    for index in range(shape.positional):
        if index < len(places):
            found[index] = places[index].name

        elif _has(parameters, "args"):
            found[index] = _REST

        else:
            return None

    for name in shape.keywords:
        if name in named and not named[name].is_positional_only:
            if name in found.values():
                return None

            found[name] = name

        elif _has(parameters, "kwargs"):
            found[name] = _REST

        else:
            return None

    return found


def _with_new_names(
    old: Parameters,
    new: Parameters,
    *,
    every: bool,
    by_type: bool,
) -> Parameters:
    """The old parameters, by the name that is now in the same place.

    Of those that no caller can name: ``every`` one, or the positional
    only ones. With ``by_type`` not if they state another type.
    """

    names = {item.name for item in new}
    old_names = {item.name for item in old}

    return tuple(
        replace(item, name=new[index].name)
        if (every or item.is_positional_only)
        and index < len(new)
        and new[index].kind == item.kind
        and item.name not in names
        and new[index].name not in old_names
        and not (by_type and _states_another_type(item, new[index]))
        else item
        for index, item in enumerate(old)
    )


def _named(
    parameters: Parameters,
) -> dict[str, Parameter]:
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


def _is_still_taken(
    item: Parameter,
    new: Parameters,
) -> bool:
    """Whether ``*args`` and ``**kwargs`` take what this one was given."""

    return _has(new, "kwargs") and (
        item.kind == "keyword" or _has(new, "args")
    )


def _renamed(
    old: Parameters,
    new: Parameters,
    *,
    by_type: bool,
) -> str | None:
    """One name that changed while everything else stayed.

    With ``by_type`` not if another type is stated as well.
    """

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
        or _is_still_taken(before, new)
        or (by_type and _states_another_type(before, after))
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

    for item in old:
        if item.kind == "args":
            if not _has(new, "args"):
                return f'no longer takes "*{item.name}"'

        elif item.kind == "kwargs":
            if not _has(new, "kwargs"):
                return f'no longer takes "**{item.name}"'

        elif item.name not in after and not _is_still_taken(item, new):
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
        if item.name not in named:
            continue

        now = named[item.name]

        if item.kind == "positional" and now.kind == "keyword":
            return f'"{item.name}" must now be named'

        if now.is_positional_only and not item.is_positional_only:
            return f'"{item.name}" can no longer be named'

    return None


def _places(
    parameters: Sequence[Parameter],
) -> dict[str, int]:
    """Where each value given without a name goes."""

    places = [
        _REST if item.kind == "args" else item.name
        for item in parameters
        if item.kind in {"positional", "args"}
    ]

    return {name: place for place, name in enumerate(places)}
