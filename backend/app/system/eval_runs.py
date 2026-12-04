"""Read the eval runs the eval CLIs save, for the Settings Accuracy section."""

import json
import math
from datetime import UTC, datetime
from pathlib import Path

from pydantic import BaseModel

from app.core.config.provider import _PROJECT_ROOT

EVAL_RUNS_DIR = _PROJECT_ROOT / ".eval-runs"

KINDS = ("retrieval", "answers", "review")


class EvalRunView(BaseModel):
    """One saved eval run."""

    kind: str
    finished_at: datetime
    set: str | None
    model: str | None
    summary: dict[str, float]
    file: str


def _is_number(value: object) -> bool:
    if not isinstance(value, int | float) or isinstance(value, bool):
        return False

    try:
        return math.isfinite(float(value))
    except OverflowError:
        return False


def _read_run(path: Path) -> EvalRunView | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None

    if not isinstance(data, dict) or data.get("kind") not in KINDS:
        return None

    summary = data.get("summary")
    finished_at = data.get("finished_at")

    if (
        not isinstance(summary, dict)
        or not isinstance(finished_at, str)
        or not all(_is_number(value) for value in summary.values())
    ):
        return None

    try:
        finished = datetime.fromisoformat(finished_at)
    except ValueError:
        return None

    return EvalRunView(
        kind=data["kind"],
        finished_at=finished,
        set=data["set"] if isinstance(data.get("set"), str) else None,
        model=data["model"] if isinstance(data.get("model"), str) else None,
        summary={str(key): float(value) for key, value in summary.items()},
        file=path.name,
    )


def latest_eval_runs(directory: Path) -> list[EvalRunView]:
    """The newest run of each kind (retrieval, answers, review), skipping unreadable files."""

    if not directory.is_dir():
        return []

    newest: dict[str, EvalRunView] = {}

    for path in directory.glob("*.json"):
        run = _read_run(path)

        if run is None:
            continue

        current = newest.get(run.kind)

        if current is None or _sort_key(run) > _sort_key(current):
            newest[run.kind] = run

    return [newest[kind] for kind in KINDS if kind in newest]


def _sort_key(run: EvalRunView) -> tuple[float, str]:
    moment = run.finished_at

    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=UTC)

    return (moment.timestamp(), run.file)
