"""Who still uses what a change removed, for ``impact.py``.

A removed definition is in no file of the staged version, so nothing
there says who uses it. The project is therefore also joined with the
old text of the file it was in, and every other file as it is now. A
place found that way counts only if it leads nowhere else now.

Known limits:

- A removed method is left out if its class may still have one of that
  name unseen, and always in TypeScript, where the bases of a class are
  not known.
- An ordinary Python module that no longer has an ``import *``: the
  names it brought are not known. In an ``__init__.py`` they are.
- An importer that reaches a TypeScript name by another name, through a
  file that renames it, is not found. The file that renames it is.
- A name a file no longer passes on is found where it is imported. Not
  found: ``import app`` with ``app.count(1)``, and what an
  ``from app import *`` got from there.
"""

from collections.abc import Collection, Iterator, Mapping
from dataclasses import dataclass, replace

from app.graph.edges import ImportEdge
from app.graph.guards import Guards, Version
from app.graph.impact_project import (
    Affected,
    Edges,
    Project,
)
from app.graph.module_names import is_module_gone, same_module
from app.graph.python_star_names import StarNames
from app.graph.removed import (
    bound_name,
    dropped_names,
    lost_names,
    offers,
    removed_definitions,
)
from app.graph.syntax import Definition, FileSyntax
from app.graph.uses import DefinitionKey, Use

_REMOVED = "was removed"


@dataclass(frozen=True)
class _Change:
    """A changed file, before and now."""

    path: str
    at: str
    old: FileSyntax
    new: FileSyntax | None


@dataclass(frozen=True)
class _Lost:
    """A file that lost names, or is gone."""

    path: str  # before the change
    at: str  # the file that imports of it reach now, or ``path``
    old: FileSyntax
    new: FileSyntax | None
    definitions: tuple[Definition, ...]
    # Name -> the imports of one the file only passed on.
    dropped: Mapping[str, tuple[Use, ...]]
    names: frozenset[str]
    # Every file that may use any of it.
    users: frozenset[str]


def removed_and_used(
    project: Project,
) -> list[Affected]:
    edges = Edges(project)
    changes = _changes(project)
    # Without its old text, no import leads to a file that is gone.
    edges_before = Edges(
        project,
        {
            item.at: replace(item.old, path=item.at)
            for item in changes
            if item.new is None
        },
    )
    guards = _guards(project, changes)
    star_names = StarNames(
        project.now.paths,
        project.syntax,
        edges.follow,
        edges_before.follow,
    )
    found: list[Affected] = []

    for group in _groups(
        _lost_files(project, changes, edges, edges_before, guards),
    ):
        search = _Search(project, group, edges, guards, star_names)

        for file in group:
            found.extend(search.affected(file))

    return found


def _groups(
    lost: list[_Lost],
) -> list[list[_Lost]]:
    """Files that can be asked about together, each group in one join.

    With the old text of a file its new text is out of sight. So a file
    that may use what another one lost is asked about apart from it, and
    so is one that lost the same name, which a third file could get from
    either. One that lost a method is always alone: an object can come
    from any file, and what that gives has to be read in its new text.
    """

    groups: list[list[_Lost]] = []
    alone: list[list[_Lost]] = []

    for file in sorted(lost, key=lambda item: (item.at, item.path)):
        if file.new is not None and not file.users - {file.at}:
            continue

        if file.new is not None and any(
            "." in item.qualified_name for item in file.definitions
        ):
            alone.append([file])

            continue

        for group in groups:
            if all(_can_share(file, other) for other in group):
                group.append(file)

                break

        else:
            groups.append([file])

    return groups + alone


def _can_share(
    file: _Lost,
    other: _Lost,
) -> bool:
    if (file.new is None) != (other.new is None):
        return False

    if not file.names.isdisjoint(other.names) and not (
        file.users & other.users
    ) <= {file.at, other.at}:
        return False

    # Files that are gone hide nothing.
    return file.new is None or (
        file.at not in other.users and other.at not in file.users
    )


def _changes(
    project: Project,
) -> list[_Change]:
    """The files that could be read, each with its place now."""

    found: list[_Change] = []

    for file in project.changed:
        path = file.old_path
        old = None if path is None else project.old_syntax(path)

        if path is None or old is None:
            continue

        at = path

        if path not in project.now.paths:
            at = same_module(path, project.now.paths) or path

        new = project.syntax(at)

        # Otherwise the file is there, but could not be read.
        if new is not None or at not in project.now.paths:
            found.append(_Change(path, at, old, new))

    return found


def _guards(
    project: Project,
    changes: list[_Change],
) -> Guards:
    old = {item.at: replace(item.old, path=item.at) for item in changes}

    return Guards(
        before=Version(
            project.now.paths.union(old),
            lambda path: old.get(path) or project.syntax(path),
        ),
        now=Version(project.now.paths, project.syntax),
    )


def _lost_files(
    project: Project,
    changes: list[_Change],
    edges: Edges,
    edges_before: Edges,
    guards: Guards,
) -> list[_Lost]:
    found: list[_Lost] = []

    for change in changes:
        path, at, old, new = change.path, change.at, change.old, change.new
        definitions = tuple(
            item
            for item in removed_definitions(old, new)
            if _can_be_told(project, at, old, item)
        )
        # Of a file that is gone, every import is looked at anyway.
        dropped = {} if new is None else _dropped(project, change, new, edges, guards)

        if new is None or definitions or dropped:
            names = frozenset(dropped).union(
                *(_names(old, new, item) for item in definitions),
            )
            users = _users(
                project,
                names,
                at,
                edges_before if new is None else edges,
            )
            found.append(
                _Lost(path, at, old, new, definitions, dropped, names, users),
            )

    return found


def _names(
    old: FileSyntax,
    new: FileSyntax | None,
    definition: Definition,
) -> tuple[str, ...]:
    if "." in definition.qualified_name:
        return (definition.name,)

    return lost_names(old, new, definition)


def _users(
    project: Project,
    names: frozenset[str],
    at: str,
    edges: Edges,
) -> frozenset[str]:
    """The files that may use one of these names of a file."""

    if "default" not in names:
        return frozenset(project.users(names))

    # Whoever imports a default gives it a name of their own.
    importers = {
        path
        for path in project.index
        for edge in edges.of(path)
        if edge.target == at and edge.name == "default"
    }
    own_names = {
        ref.alias
        for path in importers
        if (syntax := project.syntax(path)) is not None
        for ref in syntax.imports
        if ref.alias and ref.name == "default"
    }

    return frozenset(
        importers | project.users((names - {"default"}) | own_names),
    )


def _can_be_told(
    project: Project,
    at: str,
    old: FileSyntax,
    definition: Definition,
) -> bool:
    owner, _, name = definition.qualified_name.rpartition(".")

    if not owner:
        return True

    if name == "__init__":
        # The class can still be called: ``impact_calls`` looks at that.
        return False

    kind = next(
        item.kind for item in old.definitions if item.qualified_name == owner
    )

    if kind != "class":
        return True

    return old.language == "python" and not project.python.may_have(at, owner, name)


def _dropped(
    project: Project,
    change: _Change,
    new: FileSyntax,
    edges: Edges,
    guards: Guards,
) -> dict[str, tuple[Use, ...]]:
    """Names a file no longer passes on, with the imports of them."""

    at = change.at
    names = dropped_names(change.old, new)

    if not names:
        return {}

    has_star = "*" in names
    before = Edges(project, {at: replace(change.old, path=at)})
    found: dict[str, list[Use]] = {}

    for path in sorted(project.index):
        for edge in edges.of(path):
            name = edge.name

            if (
                edge.target != at
                or name is None
                # It does not say what it is for.
                or name == "*"
            ):
                continue

            if (
                name in names
                or (
                    has_star
                    and not offers(new, name)
                    # The star led to a file that has it.
                    and before.targets(edge) - edges.targets(edge)
                )
            ) and not guards.goes_on_without(path, at, name):
                found.setdefault(name, []).append(_import(edge, name))

    return {name: tuple(uses) for name, uses in found.items()}


class _Search:
    """Looks for uses in the staged version with some old files in it."""

    def __init__(
        self,
        project: Project,
        files: list[_Lost],
        edges_now: Edges,
        guards: Guards,
        star_names: StarNames,
    ) -> None:
        self._project = project
        self._guards = guards
        self._old = {
            file.at: replace(file.old, path=file.at) for file in files
        }
        self._users = {
            path for file in files for path in file.users
        }.difference(self._old)
        self._before = project.uses_with_old(
            {file.at: project.old_text(file.path) for file in files},
            self._users,
        )
        self._edges_before = Edges(project, self._old)
        self._edges_now = edges_now
        self._star_names = star_names
        # Path -> what its places name in the staged version.
        self._named_now: dict[str, set[tuple[int, int, str, str]]] = {}

    def affected(
        self,
        file: _Lost,
    ) -> Iterator[Affected]:
        modules = self._module_imports(file) if file.new is None else {}
        covered: set[str] = set()
        dropped = dict(file.dropped)

        for item in file.definitions:
            name = item.qualified_name
            uses = self._uses(file, item)
            uses.extend(self._passed_on(file, name, dropped.pop(name, ())))
            uses = list(dict.fromkeys(uses))
            covered.update(use.path for use in uses)

            if uses:
                yield Affected(
                    path=file.path,
                    name=name,
                    what=_REMOVED,
                    uses=_with_imports(uses, modules),
                    is_removed=True,
                    called_by=item.called_by,
                )

        for name, imports in dropped.items():
            yield Affected(
                path=file.path,
                name=name,
                what=_REMOVED,
                uses=tuple(self._passed_on(file, name, imports)),
                is_removed=True,
            )

        others = tuple(
            use for path, use in modules.items() if path not in covered
        )

        if others:
            yield Affected(
                path=file.path,
                name=file.path.rpartition("/")[2],
                what=_REMOVED,
                uses=others,
                is_removed=True,
            )

    def _uses(
        self,
        file: _Lost,
        definition: Definition,
    ) -> list[Use]:
        name = definition.qualified_name
        found = {
            use: None
            for use in self._before.get((file.at, name), ())
            if use.path not in self._old and not self._leads_elsewhere(use)
        }

        if "." in name:
            # The class is still there, so no import fails.
            return list(found)

        if file.old.language == "typescript":
            found.update(
                dict.fromkeys(self._typescript_imports(file, definition)),
            )

        fine = {
            path
            for path in {use.path for use in found}
            if self._guards.goes_on_without(path, file.at, name)
            or self._may_still_have(path, file, name)
        }

        return [use for use in found if use.path not in fine]

    def _may_still_have(
        self,
        path: str,
        file: _Lost,
        name: str,
    ) -> bool:
        """Whether a Python file may get a name in another way now.

        That is so only if it had the name through an ``import *``, its
        own or one of the file that it imports the name from.
        """

        syntax = self._project.syntax(path)

        if syntax is None or syntax.language != "python":
            return False

        if any(
            name in use.split(".")[1:] for use, _ in syntax.module_uses
        ):
            # ``tokens.count`` is lost, whatever else there is.
            return False

        # The files between, for each import that says the name.
        origins = [
            self._edges_before.follow(path, ref) - {file.at}
            for ref in syntax.imports
            if ref.name == name
        ]

        if not origins and any(ref.name == "*" for ref in syntax.imports):
            origins = [{path}]

        return bool(origins) and all(
            any(self._star_names.may_have(item, name) for item in between)
            for between in origins
        )

    def _passed_on(
        self,
        file: _Lost,
        name: str,
        imports: Collection[Use],
    ) -> Iterator[Use]:
        """These imports of a name, and what their files do with it."""

        yield from imports

        lines = {(use.path, use.line) for use in imports}

        for key in sorted(self._origins(file.at, name)) if lines else ():
            uses = self._before.get(key, ())
            paths = {
                use.path
                for use in uses
                if use.kind == "import" and (use.path, use.line) in lines
            }

            yield from (
                use
                for use in uses
                if use.path in paths and use.kind != "import"
            )

    def _origins(
        self,
        path: str,
        name: str,
    ) -> set[DefinitionKey]:
        """Where a name of a file may come from, through its imports."""

        found: set[DefinitionKey] = set()
        waiting = [(path, name)]

        while waiting:
            key = waiting.pop()
            path, name = key
            syntax = self._old.get(path) or self._project.syntax(path)

            if key in found or syntax is None:
                continue

            found.add(key)
            here = {name} | {
                local for exported, local in syntax.exports if exported == name
            }
            imports = {
                (ref.line, ref.name)
                for ref in syntax.imports
                if ref.name == "*" or bound_name(ref) in here
            }
            waiting.extend(
                (edge.target, name if edge.name == "*" else edge.name)
                for edge in self._edges_before.of(path)
                if edge.name and (edge.line, edge.name) in imports
            )

        return found

    def _leads_elsewhere(
        self,
        use: Use,
    ) -> bool:
        """Whether the same place names another definition now."""

        if use.path not in self._named_now:
            self._named_now[use.path] = {
                _place(other) for other in self._project.now.uses_in(use.path)
            }

        return _place(use) in self._named_now[use.path]

    def _typescript_imports(
        self,
        file: _Lost,
        definition: Definition,
    ) -> Iterator[Use]:
        names = lost_names(file.old, file.new, definition)

        for edge in self._edges_to(file, self._users):
            if edge.name in names and not any(
                target != file.at and self._defines(target, edge.name)
                for target in self._edges_now.targets(edge)
            ):
                yield _import(edge, definition.qualified_name)

    def _defines(
        self,
        path: str,
        name: str,
    ) -> bool:
        syntax = self._project.syntax(path)

        if syntax is None:
            return False

        defined = {item.qualified_name for item in syntax.definitions}

        return any(
            name == exported and local in defined
            for exported, local in syntax.exports
        )

    def _module_imports(
        self,
        file: _Lost,
    ) -> dict[str, Use]:
        """The first import of a file that is gone, in each other file."""

        found: dict[str, Use] = {}

        for edge in self._edges_to(file, self._project.index):
            if (
                edge.path not in found
                and is_module_gone(
                    file.path,
                    edge.name,
                    self._edges_before.targets(edge),
                    self._edges_now.targets(edge),
                    self._project.now.paths,
                )
                and not self._guards.goes_on_without(edge.path, file.at, None)
            ):
                found[edge.path] = _import(edge, "")

        return found

    def _edges_to(
        self,
        file: _Lost,
        users: Collection[str],
    ) -> Iterator[ImportEdge]:
        """The imports in these files that reach a file."""

        for path in sorted(users):
            if path not in self._old:
                for edge in self._edges_before.of(path):
                    if edge.target == file.at:
                        yield edge


def _place(
    use: Use,
) -> tuple[int, int, str, str]:
    return (
        use.line,
        use.end_line,
        use.kind,
        use.target[1].rpartition(".")[2],
    )


def _import(
    edge: ImportEdge,
    name: str,
) -> Use:
    return Use(
        (edge.target, name),
        edge.path,
        edge.line,
        edge.line,
        "",
        "import",
    )


def _with_imports(
    uses: list[Use],
    modules: Mapping[str, Use],
) -> tuple[Use, ...]:
    """Add the import of a file that is gone where the name has none."""

    importing = {use.path for use in uses if use.kind == "import"}
    added = {
        use.path: modules[use.path]
        for use in uses
        if use.path in modules and use.path not in importing
    }

    return (*added.values(), *uses)
