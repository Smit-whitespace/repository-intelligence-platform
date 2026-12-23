"""Follow an import to a file of the project."""

from dataclasses import dataclass


@dataclass(frozen=True)
class ImportEdge:
    """An import in ``path`` that reaches the project file ``target``."""

    path: str
    target: str
    name: str | None
    line: int
    end_line: int


@dataclass(frozen=True)
class NotFollowed:
    """An import that could not be followed, or a file that could not be read."""

    path: str
    line: int
    what: str
    """The import as written, or why the file was not read."""


@dataclass(frozen=True)
class Resolved:
    edges: tuple[ImportEdge, ...]
    not_followed: tuple[NotFollowed, ...]
