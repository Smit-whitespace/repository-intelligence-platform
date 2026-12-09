"""How an entry point that is tied to one repository asks the model.

The MCP tool and the HTTP stream read the staged change once, ask the model
about that one read, and check at the end which files changed meanwhile. They
differ in what they do with the progress and the opinion, not in this.
"""

from collections.abc import Callable, Generator
from pathlib import Path
from typing import cast

from app.review.opinion.change import changed_since
from app.review.opinion.model_choice import ReviewModel
from app.review.opinion.models import Change, Opinion, Progress
from app.review.opinion.reviewer import OpinionReviewer


def review_change(
    top: Path,
    change: Change,
    review_model: Callable[[], ReviewModel],
) -> Generator[Progress | Opinion]:
    """Progress before each request, then the opinion; the model is chosen now.

    A generator, so closing it stops the review before its next request.
    ``top`` is the repository the ``change`` was read from.
    """

    return cast(
        "Generator[Progress | Opinion]",
        OpinionReviewer(
            review_model(),
        ).review(
            change,
            lambda: changed_since(top, change),
        ),
    )


def opinion_of(stream: Generator[Progress | Opinion]) -> Opinion:
    """Run ``stream`` to its opinion, and stop it there whatever happens."""

    try:
        opinion = next(
            (item for item in stream if isinstance(item, Opinion)),
            None,
        )

    finally:
        stream.close()

    if opinion is None:
        raise RuntimeError("the review gave no opinion")

    return opinion
