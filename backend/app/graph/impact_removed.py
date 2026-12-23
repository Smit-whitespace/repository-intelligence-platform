"""Who still uses what a change removed, for ``impact.py``.

A removed definition is in no file of the staged version, so nothing
there says who uses it. The project is therefore also joined with the
old text of the file it was in, and every other file as it is now. A
place found that way counts only if it leads nowhere else now.

Known limits:

- A removed method is left out if its class may inherit one of that name
  from outside the project, and always in TypeScript, where the bases of
  a class are not known.
- A name that a file only passed on is seen only if that file is gone.
- An importer that reaches a TypeScript name by another name, through a
  file that renames it, is not found. The file that renames it is.
"""

from collections.abc import Iterator, Mapping
from dataclasses import dataclass, replace

from app.graph.edges import ImportEdge
from app.graph.impact_project import (
    Affected,
    Edges,
    Project,
    module_name,
    same_module,
)
from app.graph.removed import lost_names, removed_definitions
from app.graph.snapshot import Snapshot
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


def removed_and_used(
    project: Project,
) -> list[Affected]:
    lost = _lost_files(project)
    gone = [file for file in lost if file.new is None]
    edges_now = Edges(project, project.now)
    found: list[Affected] = []

    # A file that is gone hides no other, so one graph is enough for all.
    # Of the others, one may use what the other lost: each is asked about
    # alone, with the new text of the rest.
    groups = [gone] if gone else []
    groups += [
        [file]
        for file in lost
        if file.new is not None and _is_mentioned(project, file)
    ]

    for group in groups:
        search = _Search(project, group, edges_now)

        for file in group:
            found.extend(search.affected(file))

    return found


def _lost_files(
    project: Project,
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

        if new is None or definitions:
            found.append(_Lost(path, at, old, new, definitions))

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

    return old.language == "python" and not project.may_inherit(at, owner)


def _is_mentioned(
    project: Project,
    file: _Lost,
) -> bool:
    """A quick look, to save a graph for names that nobody uses."""

    words = set()

    for item in file.definitions:
        words.update(_words(file, item))

    return any(
        word in text
        for path, text in project.index.items()
        if path != file.at
        for word in words
    )


def _words(
    file: _Lost,
    definition: Definition,
) -> set[str]:
    """What a file has to contain to use a definition."""

    if "." in definition.qualified_name:
        return {definition.name}

    return {
        module_name(file.path) if name == "default" else name
        for name in lost_names(file.old, file.new, definition)
    }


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
        self._before: Snapshot = project.with_old(
            {file.at: project.old_text(file.path) for file in files},
        )
        self._edges_before = Edges(project, self._before, self._old)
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
            uses = self._uses(file, item)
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
            for use in self._before.uses_of((file.at, name))
            # Through another class: that one still has the method.
            if use.through is None
            and use.path not in self._old
            and not self._leads_elsewhere(use)
        }

        if file.old.language == "typescript" and "." not in name:
            found.update(
                dict.fromkeys(self._typescript_imports(file, definition)),
            )

        return list(found)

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

        for path, edge in self._edges_to(file, _words(file, definition)):
            if edge.name in names and not any(
                other.target != file.at
                and self._defines(other.target, edge.name)
                for other in self._edges_now.of(path)
                if (other.line, other.name) == (edge.line, edge.name)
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

        for path, edge in self._edges_to(file, {module_name(file.path)}):
            if path not in found and self._is_broken(file, path, edge):
                found[path] = _import(edge, "")

        return found

    def _is_broken(
        self,
        file: _Lost,
        path: str,
        edge: ImportEdge,
    ) -> bool:
        """Whether the import itself reaches the file that is gone."""

        def targets(edges: Edges) -> set[str]:
            return {
                item.target
                for item in edges.of(path)
                if (item.line, item.name) == (edge.line, edge.name)
            }

        now = targets(self._edges_now)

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
        return not now <= targets(self._edges_before) and not any(
            module_name(target) == module_name(file.path) for target in now
        )

    def _edges_to(
        self,
        file: _Lost,
        words: set[str],
    ) -> Iterator[tuple[str, ImportEdge]]:
        """The imports that reach a file, in files with one of the words."""

        for path, text in sorted(self._project.index.items()):
            if path not in self._old and any(word in text for word in words):
                for edge in self._edges_before.of(path):
                    if edge.target == file.at:
                        yield path, edge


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
