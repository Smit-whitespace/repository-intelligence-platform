"""Run the review checks over a repository's own history.

Every non-merge commit (up to a limit) is diffed against its first parent
with the same safety flags as ``staged_diff`` and run through
``review_parsed``. Secret-like paths are excluded from the diff, so their
content never enters this process.

Limitation: ``example_values`` is empty here, so RIP-S1 case (b), a test
holding a value from an example file, cannot fire on history.
"""

import json
import statistics
import time
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

from app.review.diff import parse_diff
from app.review.engine import review_parsed
from app.review.git import StagedPath, is_secret_staged, run_git
from app.review.report import ReviewReport

EMPTY_TREE = "4b825dc642cb6eb9a060e54bf8d69288fbca4dd8"
"""Git's empty tree. A repository may not store this object, so the root
commit is read with ``diff-tree --root``, which diffs against it."""
LABELS_PATH = Path(__file__).with_name("history_labels.json")

_DIFF_FLAGS = [
    "--no-ext-diff",
    "--no-textconv",
    "--no-color",
    "--src-prefix=a/",
    "--dst-prefix=b/",
    "--submodule=short",
]


@dataclass(frozen=True)
class HistoryFinding:
    key: str
    check_id: str
    path: str
    line: int | None
    side: str
    message: str


@dataclass(frozen=True)
class CommitResult:
    sha: str
    seconds: float
    findings: tuple[HistoryFinding, ...]

    @property
    def counts(self) -> dict[str, int]:
        return dict(Counter(f.check_id for f in self.findings))


@dataclass(frozen=True)
class HistoryResult:
    commits: tuple[CommitResult, ...]
    limit: int

    @property
    def commit_count(self) -> int:
        return len(self.commits)

    @property
    def findings(self) -> tuple[tuple[str, HistoryFinding], ...]:
        return tuple((c.sha, f) for c in self.commits for f in c.findings)

    @property
    def counts_by_check(self) -> dict[str, int]:
        return dict(sorted(Counter(f.check_id for _, f in self.findings).items()))

    @property
    def median_seconds(self) -> float:
        return statistics.median(c.seconds for c in self.commits) if self.commits else 0.0

    @property
    def max_seconds(self) -> float:
        return max((c.seconds for c in self.commits), default=0.0)


def finding_key(check_id: str, path: str, line: int | None, side: str) -> str:
    """The stable key a hand label is stored under."""

    return f"{check_id} {path}:{line if line is not None else '-'} {side}"


def exclusion_pathspecs(entries: list[StagedPath]) -> list[str]:
    """Pathspecs that keep secret-like paths out of the diff, covering both
    the old and the new path of a rename or copy."""

    specs: list[str] = []
    for item in entries:
        if is_secret_staged(item):
            specs.append(f":(exclude,literal){item.path}")
            if item.old_path is not None:
                specs.append(f":(exclude,literal){item.old_path}")
    return specs


def _compare(parent: str, commit: str) -> list[str]:
    if parent == EMPTY_TREE:
        return ["diff-tree", "--root", "--no-commit-id", "-r", commit]
    return ["diff", parent, commit]


def _name_status(repo: Path, parent: str, commit: str) -> list[StagedPath]:
    output = run_git(repo, [*_compare(parent, commit), "--name-status", "-z", "-M", "-C"])
    fields = output.split("\0")
    entries: list[StagedPath] = []
    index = 0
    while index < len(fields) and fields[index]:
        status = fields[index]
        if status[0] in "RC":
            entries.append(StagedPath(fields[index + 2], status, fields[index + 1]))
            index += 3
        else:
            entries.append(StagedPath(fields[index + 1], status, None))
            index += 2
    return entries


def _first_parent(repo: Path, commit: str) -> str:
    fields = run_git(repo, ["rev-list", "--parents", "-n", "1", commit]).split()
    return fields[1] if len(fields) > 1 else EMPTY_TREE


def require_complete(report: ReviewReport) -> ReviewReport:
    """Stop the measurement if a check crashed: its findings would be missing,
    which would look like a clean result."""

    if report.not_run:
        names = ", ".join(f"{item.check} ({item.reason})" for item in report.not_run)
        raise RuntimeError(f"checks did not run: {names}")
    return report


def _review_commit(repo: Path, commit: str) -> CommitResult:
    parent = _first_parent(repo, commit)
    entries = _name_status(repo, parent, commit)
    args = [*_compare(parent, commit), "-p", "-U3", "-M", "-C", *_DIFF_FLAGS]
    specs = exclusion_pathspecs(entries)
    if specs:
        args.extend(["--", *specs])
    text = run_git(repo, args)

    started = time.perf_counter()
    files = parse_diff(text)
    report = require_complete(
        review_parsed(files, entries, {}, block=False, accept_reviewed=False, is_rip=True)
    )
    seconds = time.perf_counter() - started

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
    return CommitResult(commit[:12], seconds, findings)


def run_history(repo: Path, limit: int = 200) -> HistoryResult:
    shas = run_git(repo, ["rev-list", "--no-merges", "-n", str(limit), "HEAD"]).split()
    return HistoryResult(tuple(_review_commit(repo, sha) for sha in shas), limit)


def load_labels(path: Path = LABELS_PATH) -> dict[str, dict[str, str]]:
    if not path.is_file():
        return {}
    data = json.loads(path.read_text(encoding="utf-8"))
    labels: dict[str, dict[str, str]] = data.get("labels", {})
    return labels


def false_alarms_per_commit(
    result: HistoryResult, labels: dict[str, dict[str, str]]
) -> float | None:
    """Findings labelled ``false`` over commits, or ``None`` with no commits."""

    if not result.commits:
        return None
    false = sum(1 for sha, f in result.findings if labels.get(sha, {}).get(f.key) == "false")
    return false / result.commit_count


def unlabelled(
    result: HistoryResult, labels: dict[str, dict[str, str]]
) -> list[tuple[str, HistoryFinding]]:
    return [(sha, f) for sha, f in result.findings if f.key not in labels.get(sha, {})]
