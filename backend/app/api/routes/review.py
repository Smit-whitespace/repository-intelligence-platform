"""Review endpoints: the model's opinion of the staged changes, for the page."""

import json
import logging
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any, cast

from fastapi import APIRouter, Depends, Query
from fastapi.responses import StreamingResponse

from app.api.events import named_event
from app.api.exception_handlers import error_status_and_detail
from app.api.response_docs import (
    BAD_REQUEST_RESPONSE,
    FORBIDDEN_RESPONSE,
    NOT_FOUND_RESPONSE,
    SERVER_ERROR_RESPONSE,
    VALIDATION_ERROR_RESPONSE,
)
from app.dependencies.providers import (
    get_code_graph,
    get_review_model_factory,
    get_workspace_opener,
)
from app.graph.service import CodeGraphService
from app.graph.snapshot import Readings
from app.review.engine import review_staged
from app.review.impact import impact_or_error
from app.review.opinion.change import read_staged_change
from app.review.opinion.flow import review_change
from app.review.opinion.model_choice import ReviewModel
from app.review.opinion.models import Opinion, Progress
from app.review.opinion.render import opinion_data
from app.review.opinion.working_copy import changed_in_working_copy
from app.review.report import render_json, safe_text
from app.review.toplevel import require_repository_top
from app.workspace.exceptions import WorkspaceError
from app.workspace.service import RepositoryWorkspace, WorkspaceOpener

logger = logging.getLogger(__name__)

router = APIRouter(
    prefix="/review",
    tags=["Review"],
)


def _open_workspace(
    root_directory: str = Query(
        ...,
        description="Absolute path of a registered RIP project root.",
        examples=[
            "/home/user/projects/my-project",
        ],
    ),
    open_workspace: WorkspaceOpener = Depends(
        get_workspace_opener,
    ),
) -> RepositoryWorkspace:
    """Open the workspace named by the request (it must be a registered project)."""

    return open_workspace(
        root_directory,
    )


@router.get(
    "/staged/stream",
    operation_id="streamStagedReview",
    summary="Stream a review of the staged changes",
    description=(
        "Review the changes staged in git, with server-sent events. `checks` "
        "comes first: the pattern report, which is complete whatever happens "
        "next. Then `impact`: the places the change may have broken, as "
        "`rip review --staged --impact --json` gives them, or `error` with the "
        "reason there are none. It holds names, paths and lines, never code. "
        "Then `progress` before each request to the model, and last "
        "`opinion`: another model's opinion, which can be wrong, with "
        "`changed_in_working_copy`, the labels of the cited excerpts whose "
        "staged lines differ from the file as it is now. An excerpt whose "
        "path masking would change has `path` null. The opinion is untrusted "
        "text written by a model that read the staged code. An error after "
        "the stream has started arrives as an `error` event carrying the "
        "status and detail the same error would return as an HTTP response; "
        "`checks` is still valid. The folder must be a registered project "
        "and the top of its git repository; if not, the answer is an HTTP "
        "error and no stream starts. Closing the connection stops the review "
        "before its next request to the model."
    ),
    response_description="Server-sent event stream.",
    responses={
        200: {
            "description": "Server-sent event stream.",
            "content": {
                "text/event-stream": {
                    "example": (
                        "event: checks\n"
                        'data: {"findings": [], "exit_code": 0}\n\n'
                        "event: impact\n"
                        'data: {"items": [{"path": "app/tokens.py", '
                        '"name": "count_tokens", "what": "was removed", '
                        '"places": [{"path": "app/jobs.py", "path_hidden": false, '
                        '"line": 3, "inside": "", "note": null, "is_import": true, '
                        '"more_uses": 1}], "more": 0, "already_updated": 0, '
                        '"through": null, "called_by": null}], "others": [], '
                        '"missing": 0}\n\n'
                        "event: progress\n"
                        'data: {"phase": "reading", "number": 1, "total": 1}\n\n'
                        "event: opinion\n"
                        'data: {"model": "qwen3:8b", "runs_on": "this machine", '
                        '"changes": [], "problems": [], "excerpts": {}, '
                        '"files": ["app/jobs.py"], "left_out": [], "seconds": 4.2, '
                        '"changed_in_working_copy": []}\n\n'
                    ),
                },
            },
        },
        **BAD_REQUEST_RESPONSE,
        **FORBIDDEN_RESPONSE,
        **NOT_FOUND_RESPONSE,
        **VALIDATION_ERROR_RESPONSE,
        **SERVER_ERROR_RESPONSE,
    },
)
def stream_staged_review(
    workspace: RepositoryWorkspace = Depends(
        _open_workspace,
    ),
    review_model: Callable[[], ReviewModel] = Depends(
        get_review_model_factory,
    ),
    code_graph: CodeGraphService = Depends(
        get_code_graph,
    ),
) -> StreamingResponse:
    """Stream the pattern report, the impact and the model's opinion of the staged changes."""

    # Before the stream starts, so these are ordinary HTTP errors.
    top = require_repository_top(
        workspace.root,
    )

    return StreamingResponse(
        review_events(
            top,
            workspace,
            review_model,
            code_graph.readings,
        ),
        media_type="text/event-stream",
    )


def review_events(
    top: Path,
    workspace: RepositoryWorkspace,
    review_model: Callable[[], ReviewModel],
    readings: Readings | None = None,
) -> Iterator[str]:
    """The events of one review. ``readings`` saves reading the same files again.

    All of this runs inside the response iterator, so the headers are not
    delayed and the work stays off the event loop. When the client goes away,
    this generator is closed where it waits, and closing it closes the review,
    which makes no further request to the model.
    """

    try:
        yield from _checks_and_impact(
            top,
            readings,
        )

        # One read of the index, which is also what the model is shown.
        change = read_staged_change(
            top,
        )

        # Nothing the model can read: no model is built and nothing is asked.
        if not change.parts:
            yield _opinion_event(
                Opinion(
                    model="",
                    runs_on="",
                    changes=[],
                    problems=[],
                    excerpts={},
                    files=[],
                    left_out=change.left_out,
                    seconds=0.0,
                ),
                workspace,
            )

            return

        stream = review_change(
            top,
            change,
            review_model,
        )

        try:
            for item in stream:
                if isinstance(item, Progress):
                    yield named_event(
                        "progress",
                        json.dumps(
                            {
                                "phase": item.step,
                                "number": item.number,
                                "total": item.total,
                            },
                        ),
                    )

                else:
                    yield _opinion_event(
                        item,
                        workspace,
                    )

        finally:
            stream.close()

    except Exception as exception:
        status_code, detail = error_status_and_detail(
            exception,
        )

        if status_code >= 500:
            # The type only: the message could quote the staged code.
            logger.error(
                "Review stream failed for %s (%s)",
                top,
                type(exception).__name__,
            )

        yield named_event(
            "error",
            json.dumps(
                {
                    "status": status_code,
                    "detail": safe_text(
                        detail,
                    ),
                },
            ),
        )


def _checks_and_impact(
    top: Path,
    readings: Readings | None,
) -> Iterator[str]:
    """The two events that need no model."""

    pattern_report = review_staged(
        top,
        block=False,
        accept_reviewed=False,
    )
    report = json.loads(
        render_json(
            pattern_report,
        ),
    )

    # The page opens the file a finding names, so it must know when
    # masking changed that name: a wrong path would open the wrong file.
    for row, reviewed in zip(
        report.get("findings", []),
        pattern_report.findings,
        strict=False,
    ):
        row["path_hidden"] = row["path"] != reviewed.finding.path

    yield named_event(
        "checks",
        json.dumps(
            report,
        ),
    )

    # Before the model, and also when there is nothing for it to read. It
    # never raises, so the events around it do not depend on it.
    impact, impact_error = impact_or_error(
        pattern_report,
        top,
        readings,
    )

    yield named_event(
        "impact",
        json.dumps(
            {"error": impact_error} if impact is None else impact,
        ),
    )


def _opinion_event(
    opinion: Opinion,
    workspace: RepositoryWorkspace,
) -> str:
    """The opinion as the page gets it: every text masked, rejected problems kept.

    The page opens the files its excerpts cite, so an excerpt's ``path`` is the
    real path or nothing: where masking changed it, it is null, because a wrong
    path would open the wrong file or none.
    """

    data = opinion_data(
        opinion,
    )

    excerpts = cast("dict[str, dict[str, Any]]", data["excerpts"])

    for label, excerpt in opinion.excerpts.items():
        if excerpts[label]["path"] != excerpt.path:
            excerpts[label]["path"] = None

    data["changed_in_working_copy"] = changed_in_working_copy(
        opinion.excerpts,
        _reader(
            workspace,
        ),
    )

    return named_event(
        "opinion",
        json.dumps(
            data,
        ),
    )


def _reader(
    workspace: RepositoryWorkspace,
) -> Callable[[str, int, int], list[str] | None]:
    """Read lines of a working file through the workspace; ``None`` if it cannot be read."""

    def read(
        path: str,
        start_line: int,
        end_line: int,
    ) -> list[str] | None:
        try:
            content = workspace.read_file(
                path=path,
                start_line=start_line,
                end_line=end_line,
            ).content

        except (WorkspaceError, OSError):
            return None

        lines = content.split("\n")

        # The last line's own line ending leaves an empty piece behind.
        if lines and lines[-1] == "":
            lines.pop()

        return lines

    return read
