"""Whose calls a change of a signature reaches, for ``impact.py``.

Standard library only.

Known limits:

- A dataclass gets its ``__init__`` from its fields, which the readers
  don't give, so a new field is only a change inside the class.
- A decorator that changes the signature is not looked at.
- ``def`` that became ``async def`` is a change inside.
- A method that became a property, or the other way round, is not looked
  for in the classes above and below.
"""

from collections.abc import Iterator
from dataclasses import dataclass, field

from app.graph.call_change import (
    Parameters,
    call_fits,
    call_fits_by_place,
    change_for_callers,
    taken_by_rest,
)
from app.graph.impact_project import Affected, Project
from app.graph.syntax import Definition, FileSyntax
from app.graph.uses import DefinitionKey, Use, is_test_path

_CHANGED_INSIDE = "changed inside"
_CALLS = frozenset({"call", "test"})
_INIT = ".__init__"

# Of one file: qualified name -> its definitions, usually one.
_ByName = dict[str, list[Definition]]


@dataclass(frozen=True)
class _Changed:
    """A function or method that has to be called differently."""

    what: str
    called_by: str | None
    # The kinds of use that have to change.
    kinds: frozenset[str] = _CALLS
    # Before, and each definition now; empty if they don't matter.
    old: Parameters = ()
    new: tuple[Parameters, ...] = ()
    # As in TypeScript, where callers write no names.
    is_by_place: bool = False
    # There, nothing says which of its signatures a call means.
    is_overloaded: bool = False

    def suits(
        self,
        use: Use,
        written_for: Parameters,
    ) -> bool:
        """Whether a call can stay as it is."""

        if self.is_by_place:
            return not self.is_overloaded and call_fits_by_place(
                use.call,
                written_for,
                self.new[-1],
            )

        return any(call_fits(use.call, written_for, item) for item in self.new)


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

    calls = []

    for (path, name), changed in found.calls.items():
        uses = tuple(_calls_of(project, path, name, changed.kinds))
        calls.append(
            Affected(
                path=path,
                name=_shown(name),
                what=changed.what,
                uses=uses,
                fitting=frozenset(
                    use for use in uses if changed.suits(use, changed.old)
                ),
                called_by=changed.called_by,
            ),
        )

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

        changed = _changed(project, pair, name, found)

        if changed is not None:
            found.calls[key] = changed

        elif (
            name in pair.before
            and name in pair.after
            and _own_text(old_lines, pair.before, name)
            != _own_text(new_lines, pair.after, name)
        ):
            found.inside[key] = pair.after[name][-1]


def _changed(
    project: Project,
    pair: _Pair,
    name: str,
    found: _Found,
) -> _Changed | None:
    """How a definition has to be called differently, if it has to be."""

    path = pair.new.path
    old = _signatures(project, pair, name, is_old=True)
    new = _signatures(project, pair, name, is_old=False)
    owner = name.removesuffix(_INIT)
    called_by = pair.after[owner if owner in pair.after else name][-1].called_by
    was_property = project.python.is_property(pair.old.path, name, old=True)
    is_property = project.python.is_property(path, name)

    if old != new or was_property != is_property:
        found.own_change.add((path, name))

    if was_property or is_property:
        if (was_property and is_property) or not old or not new:
            return None

        return _Changed(
            "is now a property" if is_property else "is now a method",
            called_by,
            frozenset({"call" if is_property else "name"}),
        )

    what = _call_change(old, new, pair.new)

    if what is None or project.python.is_fixture(path, name):
        return None

    return _Changed(
        what,
        called_by,
        _CALLS,
        old[-1],
        tuple(new),
        is_by_place=pair.new.language == "typescript",
        is_overloaded=len(old) > 1 or len(new) > 1,
    )


def _signatures(
    project: Project,
    pair: _Pair,
    name: str,
    *,
    is_old: bool,
) -> list[Parameters]:
    """The parameters of each definition; empty if they aren't known."""

    items, others = (
        (pair.before, pair.after) if is_old else (pair.after, pair.before)
    )
    path = pair.old.path if is_old else pair.new.path

    if name not in items:
        return project.python.constructor(
            path,
            name.removesuffix(_INIT),
            old=is_old,
        )

    if items[name][-1].kind == "class":
        # Of a class that stays one, ``__init__`` is looked at.
        return (
            project.python.constructor(path, name, old=is_old)
            if name in others and others[name][-1].kind == "function"
            else []
        )

    return [
        item.parameters for item in items[name] if item.parameters is not None
    ]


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

    if None not in changes:
        return changes[-1]

    if syntax.language == "typescript" and len(old) == len(new) == 1:
        return taken_by_rest(old[0], new[0])

    return None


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
    kinds: frozenset[str],
) -> Iterator[Use]:
    """Uses of exactly this definition, not of one related to it."""

    syntax = project.syntax(path)

    if syntax is None or name not in _by_name(syntax):
        # A class that has no ``__init__`` of its own now.
        name = name.removesuffix(_INIT)

    yield from (
        use
        for use in project.now.uses_of((path, name))
        if use.through is None and use.kind in kinds
    )


def _related(
    project: Project,
    found: _Found,
) -> list[Affected]:
    """Methods that stand in for a changed one and did not follow it."""

    result: dict[tuple[DefinitionKey, str], Affected] = {}

    # In a fixed order, so that ``through`` is always the same class.
    for (path, name), changed in sorted(
        found.calls.items(),
        key=lambda entry: (entry[0][1], entry[0][0]),
    ):
        if not changed.new:
            continue

        reaching = {
            _place(use)
            for use in project.now.uses_of((path, name))
            if use.through is not None and use.kind in _CALLS
        }

        for key, other in _left_behind(project, found, (path, name)):
            uses = [
                Use(key, key[0], other.line, other.line, key[1], "name"),
                *(
                    use
                    for use in _calls_of(project, *key, changed.kinds)
                    if _place(use) in reaching
                    and (
                        _is_overloaded(project, key)
                        or not changed.suits(use, other.parameters or ())
                    )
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
                through=known.through if known else name.rpartition(".")[0],
                called_by=other.called_by,
            )

    return list(result.values())


def _left_behind(
    project: Project,
    found: _Found,
    changed: DefinitionKey,
) -> Iterator[tuple[DefinitionKey, Definition]]:
    """Methods related to a changed one that don't suit it any more."""

    method = _definition(project, changed)
    syntax = project.syntax(changed[0])

    if method is None or syntax is None:
        return

    above = _classes_above(project, _owner(changed))

    for key in project.now.related(changed):
        other = _definition(project, key)

        # One with a new signature of its own is judged by that.
        if other is None or key in found.own_change:
            continue

        # Calls written for the upper method have to suit the lower one.
        upper, lower = (
            (other, method) if _owner(key) in above else (method, other)
        )

        if (
            upper.parameters is not None
            and lower.parameters is not None
            and change_for_callers(
                upper.parameters,
                lower.parameters,
                syntax.language,
            )
        ):
            yield key, other


def _owner(
    method: DefinitionKey,
) -> DefinitionKey:
    return method[0], method[1].rpartition(".")[0]


def _place(
    use: Use,
) -> tuple[str, int, int, str]:
    return use.path, use.line, use.end_line, use.kind


def _definition(
    project: Project,
    key: DefinitionKey,
) -> Definition | None:
    syntax = project.syntax(key[0])
    items = {} if syntax is None else _by_name(syntax)

    return items[key[1]][-1] if key[1] in items else None


def _is_overloaded(
    project: Project,
    key: DefinitionKey,
) -> bool:
    """Whether a TypeScript method has several signatures."""

    syntax = project.syntax(key[0])

    return (
        syntax is not None
        and syntax.language == "typescript"
        and len(_by_name(syntax).get(key[1], ())) > 1
    )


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
