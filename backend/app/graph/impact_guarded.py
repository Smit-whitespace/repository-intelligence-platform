"""Uses that the code goes on without, for ``impact_removed.py``.

An import under ``except ImportError`` that fails is not broken, and
neither is what the code does with it. The file can still use the same
name by another import, which nothing guards. Standard library only.
"""

import re

from app.graph.impact_project import Edges, Project
from app.graph.removed import bound_name
from app.graph.syntax import ImportRef
from app.graph.uses import Use


def without_guarded(
    project: Project,
    edges: Edges,
    target: str,
    uses: list[Use],
) -> list[Use]:
    """Leave out uses of a file that the code goes on without.

    ``edges`` leads to the file, ``target``, as it was.
    """

    found: list[Use] = []
    known: dict[str, tuple[list[ImportRef], list[ImportRef]]] = {}

    for use in uses:
        path = use.path

        if path not in known:
            known[path] = _imports_of(project, edges, target, path)

        guarded, others = known[path]

        if not guarded or (
            others and not _is_through(project, use, guarded, others)
        ):
            found.append(use)

    return found


def _imports_of(
    project: Project,
    edges: Edges,
    target: str,
    path: str,
) -> tuple[list[ImportRef], list[ImportRef]]:
    """The imports that lead to a file: guarded ones, and others."""

    syntax = project.syntax(path)
    lines = {
        (edge.line, edge.name)
        for edge in edges.of(path)
        if edge.target == target
    }
    refs = [
        ref
        for ref in (() if syntax is None else syntax.imports)
        if (ref.line, ref.name) in lines
    ]

    return (
        [ref for ref in refs if ref.may_fail],
        [ref for ref in refs if not ref.may_fail],
    )


def _is_through(
    project: Project,
    use: Use,
    guarded: list[ImportRef],
    others: list[ImportRef],
) -> bool:
    """Whether a use has its name from a guarded import only."""

    if use.kind == "import":
        return use.line in {ref.line for ref in guarded}

    names = {bound_name(ref) for ref in guarded}.difference(
        bound_name(ref) for ref in others
    )
    lines = project.index[use.path].splitlines()
    text = "\n".join(lines[use.line - 1 : use.end_line])

    return any(
        re.search(rf"(?<![\w.]){re.escape(name)}(?!\w)", text)
        for name in names
    )
