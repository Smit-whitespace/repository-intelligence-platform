"""Run the review checks over the external set of AI-written diffs.

Each ``<id>.diff`` in the folder is parsed and passed to ``review_parsed``
with no git and no network. ``example_values`` is built from the example
files inside the same diff, with the engine's own filter. The collector
masks credential-shaped tokens before saving, so RIP-S1 and RIP-S2 cannot be
measured on real tokens by this set.
"""

import json
import re
import time
from pathlib import Path, PurePosixPath

from app.core.security.secret_files import is_example_name
from app.review.diff import FileDiff, parse_diff
from app.review.engine import review_parsed
from app.review.git import StagedPath
from app.review.values import secret_values
from eval.review.history import (
    CommitResult,
    HistoryFinding,
    HistoryResult,
    finding_key,
    require_complete,
)

EXTERNAL_DIR = Path(__file__).with_name("external")
LABELS_NAME = "labels.json"
_HEADER = re.compile(r"^diff --git a/(.+) b/(.+)$")

LIMITATION = (
    "tokens in these diffs are masked, so RIP-S1 and RIP-S2 cannot be "
    "measured on real tokens"
)


def staged_paths(text: str) -> list[StagedPath]:
    """Build the staged-path list from the ``diff --git`` headers."""

    entries: list[StagedPath] = []
    old: str | None = None
    new: str | None = None
    status = "M"

    def flush() -> None:
        if new is not None:
            moved = status in ("R", "C")
            entries.append(StagedPath(new, status, old if moved else None))

    for line in text.splitlines():
        match = _HEADER.match(line)
        if match is not None:
            flush()
            old, new, status = match.group(1), match.group(2), "M"
        elif line.startswith("new file mode"):
            status = "A"
        elif line.startswith("deleted file mode"):
            status = "D"
        elif line.startswith("rename from "):
            status = "R"
        elif line.startswith("copy from "):
            status = "C"
    flush()
    return entries


def example_values_in(files: list[FileDiff]) -> dict[str, str]:
    values: dict[str, str] = {}
    for file in files:
        name = PurePosixPath(file.path).name
        if not is_example_name(name):
            continue
        for hunk in file.hunks:
            for line in hunk.lines:
                if line.side == "removed":
                    continue
                for value in secret_values(line.text):
                    values.setdefault(value, file.path)
    return values


def _review_diff(path: Path) -> CommitResult:
    text = path.read_text(encoding="utf-8", errors="replace")
    files = parse_diff(text)
    started = time.perf_counter()
    report = review_parsed(
        files,
        staged_paths(text),
        example_values_in(files),
        block=False,
        accept_reviewed=False,
        seconds=0.0,
    )
    seconds = time.perf_counter() - started
    require_complete(report)
    findings = tuple(
        HistoryFinding(
            finding_key(f.check_id, f.path, f.line, f.side),
            f.check_id,
            f.path,
            f.line,
            f.side,
            f.message,
        )
        for f in (item.finding for item in report.findings)
    )
    return CommitResult(path.stem, seconds, findings)


def run_external(folder: Path = EXTERNAL_DIR) -> HistoryResult:
    paths = sorted(folder.glob("*.diff"))
    return HistoryResult(tuple(_review_diff(p) for p in paths), len(paths))


def load_external_labels(folder: Path = EXTERNAL_DIR) -> dict[str, dict[str, str]]:
    path = folder / LABELS_NAME
    if not path.is_file():
        return {}
    data = json.loads(path.read_text(encoding="utf-8"))
    labels: dict[str, dict[str, str]] = data.get("labels", {})
    return labels
