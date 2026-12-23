"""The result type shared by every check."""

from dataclasses import dataclass
from typing import Literal


@dataclass(frozen=True)
class Finding:
    check_id: str
    path: str
    line: int | None
    side: Literal["added", "removed", "file"]
    message: str
    informational: bool = False
    can_accept: bool = True
    always_blocks: bool = False
    accept_without_note: bool = False
    """The file's format cannot hold a note, so ``--accept-reviewed`` is enough."""
