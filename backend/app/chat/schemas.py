"""Chat API schemas."""

from pydantic import BaseModel
from pydantic import ConfigDict
from pydantic import Field

from app.citations.models import AnswerCitations
from app.indexing.models import FreshnessResult


class ChatRequest(BaseModel):
    """Chat request."""

    query: str = Field(
        description="User question to answer using repository context.",
        examples=[
            "Explain the editing workflow.",
        ],
    )

    root_directory: str | None = Field(
        default=None,
        description="Active project root directory for scoping retrieval.",
        examples=[
            "/home/user/projects/my-project",
        ],
    )

    model_config = ConfigDict(
        json_schema_extra={
            "example": {
                "query": "Explain the editing workflow.",
                "root_directory": "/home/user/projects/my-project",
            },
        },
    )


class ChatResponse(BaseModel):
    """Chat response."""

    content: str = Field(
        description="Generated repository-aware answer.",
        examples=[
            "The editing workflow creates a ChangeSet before applying it.",
        ],
    )

    index: FreshnessResult | None = Field(
        default=None,
        description="How the index was brought up to date before this "
        "answer; absent when no project root was given.",
    )

    citations: AnswerCitations | None = Field(
        default=None,
        description="How the answer's claims and cited lines checked out "
        "against the files as they are now. A cited claim means the cited "
        "lines are in the file, never that the claim is true. Absent when "
        "the answer was empty or could not be checked.",
    )

    model_config = ConfigDict(
        json_schema_extra={
            "example": {
                "content": (
                    "The editing workflow creates a ChangeSet before applying it."
                ),
            },
        },
    )
