"""Measure the review checks.

    cd backend
    python -m eval.review [--history-repo PATH] [--limit N] [--external DIR] [--json PATH]

Always runs the planted cases. Runs this repository's history when
``--history-repo`` is given. The external set is collected separately;
without a directory it is reported as not collected. Offline.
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
from eval.review.planted import PlantedResult, run_planted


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
    if args.history_repo is not None:
        history = run_history(args.history_repo, args.limit)
        rate, unlabelled_count = _print_history(history)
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

    if args.external is not None and args.external.is_dir():
        print(f"External set: found at {args.external}; not measured by this task")
        output["external"] = "found"
    else:
        print("External set: not collected")
        output["external"] = "not collected"

    if args.json_path is not None:
        args.json_path.parent.mkdir(parents=True, exist_ok=True)
        args.json_path.write_text(json.dumps(output, indent=2), encoding="utf-8")

    if unlabelled_count:
        print(f"FAILED: {unlabelled_count} history findings have no label in history_labels.json")
        sys.exit(1)


if __name__ == "__main__":
    main()
