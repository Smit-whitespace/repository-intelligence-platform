"""Measure the review checks.

    cd backend
    python -m eval.review [--history-repo PATH] [--limit N] [--external DIR] [--json PATH]

Always runs the planted cases. Runs this repository's history when
``--history-repo`` is given, and the external set of AI-written diffs when
``--external`` names its folder (collected separately; without it the set is
reported as not collected). Offline.
"""

import argparse
import json
import sys
from pathlib import Path

from eval.review.history import (
    HistoryResult,
    false_alarms_per_commit,
    load_labels,
    run_history,
    unlabelled,
)
from eval.review.external import LIMITATION, load_external_labels, run_external
from eval.review.planted import PlantedResult, run_planted
from eval.runs import default_run_path, run_record


def _print_planted(result: PlantedResult) -> None:
    print("Planted cases")
    print(f"  cases: {result.cases}")
    print(f"  recall: {result.recall:.3f}")
    print(f"  clean cases: {result.clean_cases}, false alarms on them: {result.clean_false_alarms}")
    print(f"  failed: {', '.join(result.failures) if result.failures else 'none'}")


def _print_history(result: HistoryResult) -> tuple[float | None, int]:
    labels = load_labels()
    print("History (example_values is empty, so RIP-S1 case (b) cannot fire)")
    print(f"  commits measured: {result.commit_count} (limit {result.limit})")
    counts = result.counts_by_check
    print(f"  findings by check: {counts if counts else 'none'}")
    print(f"  total findings: {len(result.findings)}")
    rate = false_alarms_per_commit(result, labels)
    missing = unlabelled(result, labels)
    if rate is None:
        print("  false alarms per commit: n/a")
    else:
        print(f"  false alarms per commit (hand-labelled): {rate:.3f}")
    print(f"  unlabelled findings: {len(missing)}")
    for sha, finding in missing:
        print(f"    unlabelled: {sha} {finding.key}")
    print(f"  seconds per commit: median {result.median_seconds:.4f}, slowest {result.max_seconds:.4f}")
    return rate, len(missing)


def _print_external(
    result: HistoryResult, labels: dict[str, dict[str, str]]
) -> tuple[float | None, int]:
    print(f"External set ({LIMITATION})")
    print(f"  diffs measured: {result.commit_count}")
    counts = result.counts_by_check
    print(f"  findings by check: {counts if counts else 'none'}")
    print(f"  total findings: {len(result.findings)}")
    rate = false_alarms_per_commit(result, labels)
    missing = unlabelled(result, labels)
    if rate is None:
        print("  false alarms per diff: n/a")
    else:
        print(f"  false alarms per diff (hand-labelled): {rate:.3f}")
    print(f"  unlabelled findings: {len(missing)}")
    for name, finding in missing:
        print(f"    unlabelled: {name} {finding.key}")
    print(f"  seconds per diff: median {result.median_seconds:.4f}, slowest {result.max_seconds:.4f}")
    return rate, len(missing)


def main() -> None:
    parser = argparse.ArgumentParser(prog="python -m eval.review", description=__doc__)
    parser.add_argument("--history-repo", type=Path)
    parser.add_argument("--limit", type=int, default=200)
    parser.add_argument("--external", type=Path)
    parser.add_argument("--json", type=Path, dest="json_path")
    args = parser.parse_args()

    planted = run_planted()
    _print_planted(planted)
    output: dict[str, object] = {
        "planted": {
            "cases": planted.cases,
            "recall": planted.recall,
            "failures": list(planted.failures),
            "clean_cases": planted.clean_cases,
            "clean_false_alarms": planted.clean_false_alarms,
        }
    }

    unlabelled_count = 0
    history_rate: float | None = None
    if args.history_repo is not None:
        history = run_history(args.history_repo, args.limit)
        history_rate, unlabelled_count = _print_history(history)
        rate = history_rate
        labels = load_labels()
        output["history"] = {
            "commits": history.commit_count,
            "limit": history.limit,
            "findings_by_check": history.counts_by_check,
            "false_alarms_per_commit": rate,
            "median_seconds": history.median_seconds,
            "max_seconds": history.max_seconds,
            "per_commit": [
                {
                    "sha": c.sha,
                    "seconds": round(c.seconds, 5),
                    "counts": c.counts,
                    "findings": [
                        {
                            "key": f.key,
                            "message": f.message,
                            "label": labels.get(c.sha, {}).get(f.key),
                        }
                        for f in c.findings
                    ],
                }
                for c in history.commits
            ],
        }
    else:
        print("History: not run (pass --history-repo)")

    external_unlabelled = 0
    if args.external is not None and args.external.is_dir():
        ext_labels = load_external_labels(args.external)
        external = run_external(args.external)
        ext_rate, external_unlabelled = _print_external(external, ext_labels)
        output["external"] = {
            "diffs": external.commit_count,
            "findings_by_check": external.counts_by_check,
            "false_alarms_per_diff": ext_rate,
            "median_seconds": external.median_seconds,
            "max_seconds": external.max_seconds,
            "limitation": LIMITATION,
        }
    else:
        print("External set: not collected")
        output["external"] = "not collected"

    summary: dict[str, float | int] = {
        "planted_recall": planted.recall,
        "planted_cases": planted.cases,
        "clean_false_alarms": planted.clean_false_alarms,
    }
    if history_rate is not None:
        summary["false_alarms_per_commit"] = history_rate

    path = args.json_path or default_run_path("review")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps({**run_record("review", summary), **output}, indent=2),
        encoding="utf-8",
    )
    print(f"Saved: {path}")

    if unlabelled_count:
        print(f"FAILED: {unlabelled_count} history findings have no label in history_labels.json")
    if external_unlabelled:
        print(f"FAILED: {external_unlabelled} external findings have no label in labels.json")
    if unlabelled_count or external_unlabelled:
        sys.exit(1)


if __name__ == "__main__":
    main()
