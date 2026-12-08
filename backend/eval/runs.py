"""Save each eval run under ``.eval-runs/`` so Settings can show the latest."""

from collections.abc import Mapping
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Literal

from app.system.eval_runs import EVAL_RUNS_DIR

EvalKind = Literal["retrieval", "answers", "review", "citations"]


def default_run_path(
    kind: EvalKind,
    now: datetime | None = None,
    directory: Path = EVAL_RUNS_DIR,
) -> Path:
    """Where this run is saved: ``<kind>-<UTC time>.json``; creates the directory.

    A name already taken moves on a second at a time, so two runs that finish
    within the same second never overwrite each other.
    """

    now = now or datetime.now(UTC)
    directory.mkdir(parents=True, exist_ok=True)

    path = directory / f"{kind}-{now:%Y%m%dT%H%M%SZ}.json"

    while path.exists():
        now += timedelta(seconds=1)
        path = directory / f"{kind}-{now:%Y%m%dT%H%M%SZ}.json"

    return path


def run_record(
    kind: EvalKind,
    summary: Mapping[str, float | int],
    *,
    set_name: str | None = None,
    model: str | None = None,
    now: datetime | None = None,
) -> dict[str, object]:
    """The fields every saved run carries; the CLIs merge them into their report."""

    return {
        "kind": kind,
        "finished_at": (now or datetime.now(UTC)).isoformat(),
        "set": set_name,
        "model": model,
        "summary": dict(summary),
    }
