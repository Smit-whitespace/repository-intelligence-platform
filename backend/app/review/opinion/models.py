"""The shapes the model-based review passes around.

Only code under ``app.review.opinion`` imports pydantic; ``rip review``
without the model stays on the standard library.
"""

from enum import StrEnum
from typing import Literal

from pydantic import BaseModel, PrivateAttr

from app.citations.models import ClaimStatus, UnverifiedReason
from app.review.diff import FileDiff


class LeftOutReason(StrEnum):
    SECRET = "secret file"
    PROTECTED = "protected folder"
    BINARY = "binary"
    SUBMODULE = "submodule"
    GENERATED = "generated"
    LOCK = "lock file"
    PROSE = "prose"
    EMPTY = "no changed lines"
    LIMIT = "over the size limit"
    UNREADABLE = "the model's answer could not be read"


class LeftOut(BaseModel):
    path: str
    reason: LeftOutReason


class ChangeExcerpt(BaseModel):
    label: str
    """``E1``, ``E2``, ... in the order excerpts are placed in parts."""

    path: str
    start_line: int | None
    """Staged line numbers; ``None`` if the excerpt holds only removed lines."""

    end_line: int | None
    removed_start: int | None
    """Committed line numbers, set only when ``start_line`` is ``None``."""

    removed_end: int | None
    text: str
    """Each line with its ``+``, ``-`` or space mark, already masked."""


class ChangePart(BaseModel):
    labels: list[str]
    text: str
    """What one request shows the model."""


class Change(BaseModel):
    parts: list[ChangePart]
    excerpts: dict[str, ChangeExcerpt]
    left_out: list[LeftOut]
    files: list[str]
    """The reviewed files, source before tests."""

    # What ``versions`` and ``changed_since`` need. Kept out of the JSON.
    _masked: dict[str, FileDiff] = PrivateAttr(default_factory=dict)
    """Reviewed files with every line masked and cut, in order."""

    _where: dict[str, tuple[str, int]] = PrivateAttr(default_factory=dict)
    """Label to (path, index of the hunk holding the excerpt)."""

    _spans: dict[str, tuple[int, int]] = PrivateAttr(default_factory=dict)
    """Label to the range of the hunk's lines the excerpt holds."""

    _prints: dict[str, str] = PrivateAttr(default_factory=dict)
    """Path to a hash of the staged diff as it was read."""


class SecondLook(StrEnum):
    CONFIRMED = "confirmed"
    REJECTED = "rejected"
    NOT_CHECKED = "not checked again"


class OpinionLine(BaseModel):
    text: str
    labels: list[str]
    status: ClaimStatus
    reason: UnverifiedReason | None = None


class Problem(OpinionLine):
    fails_when: str
    second_look: SecondLook
    explanation: str


class Opinion(BaseModel):
    model: str
    runs_on: str
    changes: list[OpinionLine]
    problems: list[Problem]
    excerpts: dict[str, ChangeExcerpt]
    """Only the excerpts the lines cite."""

    files: list[str]
    left_out: list[LeftOut]
    seconds: float


class Progress(BaseModel):
    step: Literal["reading", "checking"]
    number: int
    total: int
