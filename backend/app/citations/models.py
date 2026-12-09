"""Citation data models: excerpts shown to the model, and how its claims checked out."""

from enum import StrEnum

from pydantic import BaseModel


class Excerpt(BaseModel):
    """A labelled piece of a repository file, as given to the model."""

    label: str
    path: str
    start_line: int
    end_line: int
    text: str


class CitationStatus(StrEnum):
    """Whether a cited excerpt still matches the file on disk."""

    VALID = "valid"
    STALE = "stale"
    UNKNOWN = "unknown"


class ClaimStatus(StrEnum):
    """Whether a claim in an answer is backed by a citation."""

    CITED = "cited"
    UNVERIFIED = "unverified"


class UnverifiedReason(StrEnum):
    """Why a claim could not be called cited."""

    MISSING = "missing"
    TOO_BROAD = "too_broad"
    STALE = "stale"
    UNKNOWN = "unknown"


class Claim(BaseModel):
    """One claim sentence from an answer, with the labels it cites."""

    text: str
    status: ClaimStatus
    reason: UnverifiedReason | None = None
    labels: list[str]


class CitedExcerpt(BaseModel):
    """What an answer's label points at, and whether that still holds."""

    path: str | None = None
    start_line: int | None = None
    end_line: int | None = None
    status: CitationStatus


class ShownRange(BaseModel):
    """Lines of one file that the model was given, whether or not it cited them."""

    path: str
    start_line: int
    end_line: int


class AnswerCitations(BaseModel):
    """All claims of an answer, plus the excerpts they cite, by label."""

    claims: list[Claim]
    excerpts: dict[str, CitedExcerpt]
    # Everything the model saw, so a weak answer can say what it was based on.
    shown: list[ShownRange] = []
