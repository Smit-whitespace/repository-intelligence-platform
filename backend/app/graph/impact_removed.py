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
"""

from collections.abc import Collection, Iterator, Mapping
from dataclasses import dataclass, field, replace

from app.graph.edges import ImportEdge
from app.graph.impact_project import (
    Affected,
    Edges,
    Project,
    module_name,
    module_word,
    same_module,
)
from app.graph.removed import (
    dropped_names,
    lost_names,
    offers,
    removed_definitions,
)
from app.graph.syntax import Definition, FileSyntax
from app.graph.uses import Use

_REMOVED = "was removed"


@dataclass(frozen=True)
class _Lost:
    """A file that lost names, or is gone."""

    path: str  # before the change
    at: str  # the file that imports of it reach now, or ``path``
    old: FileSyntax
    new: FileSyntax | None
    definitions: tuple[Definition, ...]
    # Name -> the imports of one the file only passed on.
    dropped: Mapping[str, tuple[Use, ...]] = field(default_factory=dict)

    def words(
        self,
    ) -> set[str]:
        """What a file has to say to use any of it."""

        words = set(self.dropped)

        for item in self.definitions:
            if "." in item.qualified_name:
                words.add(item.name)

            else:
                words.update(
                    module_word(self.path) if name == "default" else name
                    for name in lost_names(self.old, self.new, item)
                )

        return words


def removed_and_used(
    project: Project,
) -> list[Affected]:
    edges = Edges(project)
    found: list[Affected] = []

    for group in _groups(project, _lost_files(project, edges)):
        search = _Search(project, group, edges)

        for file in group:
            found.extend(search.affected(file))

    return found


def _groups(
    project: Project,
    lost: list[_Lost],
) -> list[list[_Lost]]:
    """Files that can be asked about together, each group in one join.

    With the old text of a file its new text is out of sight. So a file
    that says a name another one lost is asked about apart from it. So is
    one that lost a method: an object can come from any file, and what
    that gives has to be read in its new text. Files that are gone hide
    nothing.
    """

    gone = [file for file in lost if file.new is None]
    groups = [gone] if gone else []
    shared: list[tuple[list[_Lost], set[str]]] = []

    for file in lost:
        words = file.words()

        if file.new is None or not project.users(words) - {file.at}:
            continue

        if any("." in item.qualified_name for item in file.definitions):
            groups.append([file])

            continue

        for group, group_words in shared:
            if group_words.isdisjoint(project.words(file.at)) and all(
                words.isdisjoint(project.words(other.at)) for other in group
            ):
                group.append(file)
                group_words |= words

                break

        else:
            shared.append(([file], words))

    return groups + [group for group, _ in shared]


def _lost_files(
    project: Project,
    edges: Edges,
) -> list[_Lost]:
    found: list[_Lost] = []

    for file in project.changed:
        path = file.old_path
        old = None if path is None else project.old_syntax(path)

        if path is None or old is None:
            continue

        at = path

        if path not in project.now.paths:
            at = same_module(path, project.now.paths) or path

        new = project.syntax(at)

        if new is None and at in project.now.paths:
            # The file is there, but could not be read.
            continue

        definitions = tuple(
            item
            for item in removed_definitions(old, new)
            if _can_be_told(project, at, old, item)
        )

        # Of a file that is gone, every import is looked at anyway.
        dropped = (
            {}
            if new is None
            else _dropped(project, at, old, new, edges)
        )

        if new is None or definitions or dropped:
            found.append(_Lost(path, at, old, new, definitions, dropped))

    return found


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
    at: str,
    old: FileSyntax,
    new: FileSyntax,
    edges: Edges,
) -> dict[str, tuple[Use, ...]]:
    """Names a file no longer passes on, with the imports of them."""

    names = dropped_names(old, new)

    if not names:
        return {}

    has_star = "*" in names
    # Of a star the names are not known, so every import is looked at.
    paths = project.index if has_star else project.users(names)
    before = Edges(project, {at: replace(old, path=at)})
    found: dict[str, list[Use]] = {}

    for path in sorted(paths):
        for edge in edges.of(path):
            name = edge.name

            if (
                edge.target != at
                or name is None
                or project.is_allowed_to_fail(path, edge.line)
            ):
                continue

            if name in names or (
                has_star
                and name != "*"
                and not offers(new, name)
                # The star led to a file that has it.
                and before.targets(edge) - edges.targets(edge)
            ):
                found.setdefault(name, []).append(_import(edge, name))

    return {name: tuple(uses) for name, uses in found.items()}


class _Search:
    """Looks for uses in the staged version with some old files in it."""

    def __init__(
        self,
        project: Project,
        files: list[_Lost],
        edges_now: Edges,
    ) -> None:
        self._project = project
        self._old = {
            file.at: replace(file.old, path=file.at) for file in files
        }
        self._users = project.users(
            {word for file in files for word in file.words()},
        ).difference(self._old)
        self._before = project.uses_with_old(
            {file.at: project.old_text(file.path) for file in files},
            self._users,
        )
        self._edges_before = Edges(project, self._old)
        self._edges_now = edges_now
        # Path -> what its places name in the staged version.
        self._named_now: dict[str, set[tuple[int, int, str, str]]] = {}

    def affected(
        self,
        file: _Lost,
    ) -> Iterator[Affected]:
        modules = self._module_imports(file) if file.new is None else {}
        covered: set[str] = set()

        for item in file.definitions:
            uses = self._without_guarded(self._uses(file, item), modules)
            covered.update(use.path for use in uses)

            if uses:
                yield Affected(
                    path=file.path,
                    name=item.qualified_name,
                    what=_REMOVED,
                    uses=_with_imports(uses, modules),
                    is_removed=True,
                    called_by=item.called_by,
                )

        for name, imports in file.dropped.items():
            yield Affected(
                path=file.path,
                name=name,
                what=_REMOVED,
                uses=(*imports, *self._uses_after(imports)),
                is_removed=True,
            )

        others = tuple(
            use
            for path, use in modules.items()
            if path not in covered
            and not self._project.is_allowed_to_fail(path, use.line)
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

        if file.old.language == "typescript" and "." not in name:
            found.update(
                dict.fromkeys(self._typescript_imports(file, definition)),
            )

        return list(found)

    def _without_guarded(
        self,
        uses: list[Use],
        modules: Mapping[str, Use],
    ) -> list[Use]:
        """Leave out files that go on without the import they have."""

        lines: dict[str, set[int]] = {}

        for use in (*uses, *modules.values()):
            if use.kind == "import":
                lines.setdefault(use.path, set()).add(use.line)

        guarded = {
            path
            for path, found in lines.items()
            if all(self._project.is_allowed_to_fail(path, line) for line in found)
        }

        return [use for use in uses if use.path not in guarded]

    def _uses_after(
        self,
        imports: Collection[Use],
    ) -> Iterator[Use]:
        """What files do with a name that they imported on these lines."""

        lines = {(use.path, use.line) for use in imports}

        for uses in self._before.values():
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
        users = self._project.users({module_word(file.path)})

        for edge in self._edges_to(file, users):
            if edge.path not in found and self._is_broken(file, edge):
                found[edge.path] = _import(edge, "")

        return found

    def _is_broken(
        self,
        file: _Lost,
        edge: ImportEdge,
    ) -> bool:
        """Whether the import itself reaches the file that is gone."""

        now = self._edges_now.targets(edge)

        if not now:
            # A folder can be imported without its __init__.py.
            return edge.name is not None or not (
                file.path.endswith("/__init__.py")
                and any(
                    other.startswith(file.path.removesuffix("__init__.py"))
                    for other in self._project.now.paths
                )
            )

        # Reached through another file, or the module is elsewhere now.
        return not now <= self._edges_before.targets(edge) and not any(
            module_name(target) == module_name(file.path) for target in now
        )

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
