"""Whose calls a change of a signature reaches, for ``impact.py``.

Standard library only.

Known limits:

- A dataclass gets its ``__init__`` from its fields, which the readers
  don't give, so a new field is only a change inside the class.
- A decorator that changes the signature is not looked at.
- ``def`` that became ``async def`` is a change inside.
"""

from collections.abc import Iterator
from dataclasses import dataclass, field
from typing import Literal

from app.graph.call_change import Parameters, change_for_callers
from app.graph.impact_project import Affected, Project
from app.graph.syntax import Definition, FileSyntax
from app.graph.uses import DefinitionKey, Use, is_test_path

_CHANGED_INSIDE = "changed inside"
_CALLS = {"call", "test"}
_INIT = ".__init__"

# Of one file: qualified name -> its definitions, usually one.
_ByName = dict[str, list[Definition]]


@dataclass(frozen=True)
class _Changed:
    """A function or method that has to be called differently."""

    what: str
    called_by: str | None


@dataclass
class _Found:
    calls: dict[DefinitionKey, _Changed] = field(default_factory=dict)
    # Definitions that changed inside only.
    inside: dict[DefinitionKey, Definition] = field(default_factory=dict)
    # Methods whose own parameters are new or not as they were.
    own_change: set[DefinitionKey] = field(default_factory=set)


@dataclass(frozen=True)
class _Pair:
    """A changed file before and after."""

    old: FileSyntax
    new: FileSyntax
    before: _ByName
    after: _ByName


def changed_calls(
    project: Project,
) -> tuple[list[Affected], list[Affected]]:
    """Definitions to call differently, and those changed inside only."""

    found = _Found()

    for file in project.changed:
        new = None if file.path is None else project.syntax(file.path)

        if new is None:
            continue

        old = (
            None if file.old_path is None else project.old_syntax(file.old_path)
        )

        if old is None:
            found.own_change.update(
                (new.path, item.qualified_name) for item in new.definitions
            )

        else:
            _compare(
                project,
                _Pair(old, new, _by_name(old), _by_name(new)),
                found,
            )

    calls = [
        Affected(
            path=path,
            name=_shown(name),
            what=changed.what,
            uses=tuple(_calls_of(project, path, name)),
            called_by=changed.called_by,
        )
        for (path, name), changed in found.calls.items()
    ]

    return (
        calls + _related(project, found),
        list(_changed_inside(project, found)),
    )


def _by_name(
    syntax: FileSyntax,
) -> _ByName:
    found: _ByName = {}

    for item in syntax.definitions:
        found.setdefault(item.qualified_name, []).append(item)

    return found


def _shown(
    name: str,
) -> str:
    """A change to ``__init__`` is one to calling the class."""

    if name.endswith(_INIT):
        return f"{name.removesuffix(_INIT)}(...)"

    return name


def _compare(
    project: Project,
    pair: _Pair,
    found: _Found,
) -> None:
    path = pair.new.path
    old_lines = _lines(project.old_text(pair.old.path))
    new_lines = _lines(project.index[path])

    # A constructor can appear or go while its class stays.
    constructors = {
        name
        for name in {*pair.before, *pair.after}
        if name.endswith(_INIT)
        and name.removesuffix(_INIT) in pair.before
        and name.removesuffix(_INIT) in pair.after
    }

    for name in dict.fromkeys([*pair.after, *sorted(constructors)]):
        key = (path, name)

        if name not in pair.before and name not in constructors:
            found.own_change.add(key)

            continue

        old = _signatures(project, pair, name, is_old=True)
        new = _signatures(project, pair, name, is_old=False)

        if old != new:
            found.own_change.add(key)

        what = _call_change(old, new, pair.new)

        if what is not None and not project.is_fixture(path, name):
            owner = name.removesuffix(_INIT)
            found.calls[key] = _Changed(
                what,
                pair.after[owner if owner in pair.after else name][-1].called_by,
            )

        elif (
            name in pair.before
            and name in pair.after
            and _own_text(old_lines, pair.before, name)
            != _own_text(new_lines, pair.after, name)
        ):
            found.inside[key] = pair.after[name][-1]


def _signatures(
    project: Project,
    pair: _Pair,
    name: str,
    *,
    is_old: bool,
) -> list[Parameters]:
    """The parameters of each definition; empty if they aren't known."""

    items = (pair.before if is_old else pair.after).get(name)

    if items is None:
        path = pair.old.path if is_old else pair.new.path
        is_plain = project.has_plain_constructor(
            path,
            name.removesuffix(_INIT),
            old=is_old,
        )

        return [()] if is_plain else []

    return [item.parameters for item in items if item.parameters is not None]


def _call_change(
    old: list[Parameters],
    new: list[Parameters],
    syntax: FileSyntax,
) -> str | None:
    """Of an overloaded function, the last definition is the real one."""

    if not old or not new:
        return None

    changes = [
        change_for_callers(old[-1], item, syntax.language) for item in new
    ]

    return None if None in changes else changes[-1]


def _lines(
    text: str,
) -> list[str]:
    """As the readers count them: a lone carriage return ends a line."""

    return text.replace("\r\n", "\n").replace("\r", "\n").split("\n")


def _own_text(
    lines: list[str],
    items: _ByName,
    name: str,
) -> list[str]:
    """The lines of a definition without those of the ones inside it."""

    inner = {
        number
        for other, found in items.items()
        if other.startswith(f"{name}.")
        for item in found
        for number in range(item.line, item.end_line + 1)
    }

    return [
        text
        for item in items[name]
        for number in range(item.line, item.end_line + 1)
        if number not in inner
        and (text := lines[number - 1].rstrip())
    ]


def _calls_of(
    project: Project,
    path: str,
    name: str,
) -> Iterator[Use]:
    """Places that call exactly this one, not one related to it."""

    uses = project.now.uses_of((path, name))

    if name.endswith(_INIT):
        owner = name.removesuffix(_INIT)
        of_class = project.now.uses_of((path, owner))

        yield from (use for use in of_class if _is_plain_base(project, use))

        syntax = project.syntax(path)

        if syntax is None or name not in _by_name(syntax):
            uses = of_class

    yield from (
        use for use in uses if use.through is None and use.kind in _CALLS
    )


def _is_plain_base(
    project: Project,
    use: Use,
) -> bool:
    """A class below that takes its base's constructor as it is.

    One with its own passes the arguments on in a call, which is a place
    itself.
    """

    if use.kind != "base":
        return False

    syntax = project.syntax(use.path)

    return syntax is not None and not any(
        item.qualified_name == f"{use.inside}{_INIT}"
        for item in syntax.definitions
    )


def _related(
    project: Project,
    found: _Found,
) -> list[Affected]:
    """Methods that stand in for a changed one and did not follow it."""

    result: dict[tuple[DefinitionKey, str], Affected] = {}

    for (path, name), changed in found.calls.items():
        owner = name.rpartition(".")[0]
        method = _definition(project, (path, name))
        above = _classes_above(project, (path, owner))
        reaching = {
            (use.path, use.line, use.end_line, use.kind)
            for use in project.now.uses_of((path, name))
            if use.through is not None and use.kind in _CALLS
        }

        for key in project.now.related((path, name)):
            other = _definition(project, key)
            syntax = project.syntax(key[0])

            if (
                key in found.own_change
                or other is None
                or method is None
                or syntax is None
                or _fits(
                    method,
                    other,
                    is_above=(key[0], key[1].rpartition(".")[0]) in above,
                    language=syntax.language,
                )
            ):
                continue

            uses = [
                Use(key, key[0], other.line, other.line, key[1], "name"),
                *(
                    use
                    for use in project.now.uses_of(key)
                    if use.through is None
                    and (use.path, use.line, use.end_line, use.kind)
                    in reaching
                ),
            ]
            known = result.get((key, changed.what))
            result[key, changed.what] = Affected(
                path=key[0],
                name=key[1],
                what=changed.what,
                uses=tuple(
                    dict.fromkeys([*(known.uses if known else ()), *uses]),
                ),
                through=known.through if known else owner,
                called_by=other.called_by,
            )

    return list(result.values())


def _fits(
    method: Definition,
    other: Definition,
    *,
    is_above: bool,
    language: Literal["python", "typescript"],
) -> bool:
    """Whether calls written for the upper method suit the lower one."""

    upper, lower = (other, method) if is_above else (method, other)

    return (
        upper.parameters is None
        or lower.parameters is None
        or change_for_callers(upper.parameters, lower.parameters, language)
        is None
    )


def _definition(
    project: Project,
    key: DefinitionKey,
) -> Definition | None:
    syntax = project.syntax(key[0])
    items = {} if syntax is None else _by_name(syntax)

    return items[key[1]][-1] if key[1] in items else None


def _classes_above(
    project: Project,
    start: DefinitionKey,
) -> set[DefinitionKey]:
    found: set[DefinitionKey] = set()
    waiting = [start]

    while waiting:
        path, name = waiting.pop()

        for use in project.now.uses_in(path):
            if (
                use.kind == "base"
                and use.inside == name
                and use.target not in found
            ):
                found.add(use.target)
                waiting.append(use.target)

    return found


def _changed_inside(
    project: Project,
    found: _Found,
) -> Iterator[Affected]:
    for (path, name), item in found.inside.items():
        uses = tuple(
            use
            for use in project.now.uses_of((path, name))
            if use.kind != "import"
        )

        # Nobody uses a test, so there is nothing to say about it.
        if uses or not is_test_path(path):
            yield Affected(
                path=path,
                name=_shown(name),
                what=_CHANGED_INSIDE,
                uses=uses,
                called_by=item.called_by,
            )
