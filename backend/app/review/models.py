"""The result type shared by every check."""

from dataclasses import dataclass
from typing import Literal


@dataclass(frozen=True)
class Finding:
    check_id: str
    path: str
    line: int | None
    side: Literal["added", "removed", "current", "file"]
    """``current``: a staged line that this change did not touch."""
    message: str
    informational: bool = False
    can_accept: bool = True
    always_blocks: bool = False
    accept_without_note: bool = False
    """No note can be written, because the file's format has no comments or the
    file may be gone, so ``--accept-reviewed`` is enough."""
