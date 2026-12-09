"""Measure how good the model's review of a change is.

    cd backend
    python -m eval.review.opinion run --set tuning|holdout|planted|external --json PATH [--only NAME]
    python -m eval.review.opinion sample --runs PATH [PATH ...] --dir DIR [--size 50]
    python -m eval.review.opinion summary --runs PATH [PATH ...] [--dir DIR]

``run`` asks the configured review model, through the product's own reviewer,
about each case and saves after every case, so an interrupted run continues
where it stopped. Past fix commits run twice: reversed, so the commit puts its
bug back, and forward, where the change is the fix and nothing is wrong. The
planted cases hold one problem each; the external set is other people's
diffs, where nobody knows what is wrong.

Whether a review is right takes a judge: ``sample`` writes what to judge, in a
form that hides the model and the set it came from, and ``summary`` reads the
answers. A number that needs an answer nobody gave prints ``not labelled``,
never 0.
"""

import argparse
import difflib
import json
import os
import random
import statistics
import sys
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any

from app.review.diff import parse_diff
from app.review.git import GitError, StagedPath, run_git
from app.review.opinion.change import CONTEXT_LINES, _PROSE_SUFFIXES, build_change
from app.review.opinion.models import Change, Opinion
from app.review.opinion.reviewer import OpinionReviewer
from app.review.paths import classify_path
from app.review.secrets import is_secret_staged
from eval.review.external import EXTERNAL_DIR
from eval.review.history import _name_status
from eval.review.opinion_cases import (
    HOLDOUT,
    PLANTED,
    TUNING,
    FixCase,
    PlantedCase,
    external_cases,
)

ROOT = Path(__file__).resolve().parents[3]
"""This repository: where the fix commits are, and the code being measured."""

SAMPLE_SIZE = 50
SEED = 19

BUG = "bug"
FINE = "fine"
PLANTED_KIND = "planted"
EXTERNAL_KIND = "external"
_WITH_A_BUG = (BUG, PLANTED_KIND)

SETS = ("tuning", "holdout", "planted", "external")

_CASES_FILE = "cases.json"
_LINES_FILE = "lines.json"
_KEY_FILE = "key.json"
_CASE_LABELS_FILE = "case-labels.json"
_LINE_LABELS_FILE = "line-labels.json"

# The same flags the staged diff is read with, so a commit reads like a staged change.
_DIFF_FLAGS = [
    "--no-ext-diff",
    "--no-textconv",
    "--no-color",
    "--src-prefix=a/",
    "--dst-prefix=b/",
]

Review = Callable[[Change], Opinion]


@dataclass(frozen=True)
class Case:
    name: str
    kind: str
    bug: str | None
    """What goes wrong; only for a change that has a bug."""

    build: Callable[[], Change]


# --- building the changes ----------------------------------------------------


def _is_source(path: str) -> bool:
    """Not a test and not prose, by the product's own path rules."""

    return (
        not classify_path(path).is_test
        and PurePosixPath(path).suffix.lower() not in _PROSE_SUFFIXES
    )


def _source_pathspecs(entries: list[StagedPath]) -> list[str]:
    specs: list[str] = []
    for item in entries:
        if is_secret_staged(item) or not _is_source(item.path):
            continue
        specs.append(f":(literal){item.path}")
        if item.old_path is not None:
            specs.append(f":(literal){item.old_path}")
    return specs


def commit_change(repo: Path, sha: str, *, reverse: bool) -> Change:
    """The source change of a commit as the model sees a staged change.

    ``reverse`` puts the commit's bug back: the diff runs from the commit to
    its parent. Secret-like files are never requested from git.
    """

    parent = f"{sha}^"
    specs = _source_pathspecs(_name_status(repo, parent, sha))
    if not specs:
        return build_change([])
    old, new = (sha, parent) if reverse else (parent, sha)
    text = run_git(
        repo,
        ["diff", f"-U{CONTEXT_LINES}", "-M", "-C", *_DIFF_FLAGS, old, new, "--", *specs],
    )
    return build_change(parse_diff(text))


def fix_cases(repo: Path, fixes: Sequence[FixCase]) -> list[Case]:
    """For each fix: the commit reversed (its bug) and forward (the fix itself)."""

    def builder(sha: str, *, reverse: bool) -> Callable[[], Change]:
        return lambda: commit_change(repo, sha, reverse=reverse)

    cases: list[Case] = []
    for fix in fixes:
        cases.append(Case(f"{fix.sha}-{BUG}", BUG, fix.bug, builder(fix.sha, reverse=True)))
        cases.append(Case(f"{fix.sha}-{FINE}", FINE, None, builder(fix.sha, reverse=False)))
    return cases


def planted_change(case: PlantedCase) -> Change:
    """Before and after text as the diff git would give, then the product's parser."""

    text = []
    for path, (before, after) in case.files.items():
        lines = difflib.unified_diff(
            before.splitlines(),
            after.splitlines(),
            f"a/{path}",
            f"b/{path}",
            n=CONTEXT_LINES,
            lineterm="",
        )
        text.append(f"diff --git a/{path} b/{path}")
        text.extend(lines)
    return build_change(parse_diff("\n".join(text) + "\n"))


def planted_cases(planted: Sequence[PlantedCase] = PLANTED) -> list[Case]:
    def builder(item: PlantedCase) -> Callable[[], Change]:
        return lambda: planted_change(item)

    return [Case(item.name, PLANTED_KIND, item.bug, builder(item)) for item in planted]


def external_case_list(folder: Path = EXTERNAL_DIR) -> list[Case]:
    def builder(path: Path) -> Callable[[], Change]:
        return lambda: build_change(
            parse_diff(path.read_text(encoding="utf-8", errors="replace"))
        )

    return [Case(path.stem, EXTERNAL_KIND, None, builder(path)) for path in external_cases(folder)]


def cases_for(set_name: str, repo: Path = ROOT, external_dir: Path = EXTERNAL_DIR) -> list[Case]:
    if set_name == "tuning":
        return fix_cases(repo, TUNING)
    if set_name == "holdout":
        return fix_cases(repo, HOLDOUT)
    if set_name == "planted":
        return planted_cases()
    if set_name == "external":
        return external_case_list(external_dir)
    raise SystemExit(f"unknown set {set_name}; use one of {', '.join(SETS)}")


# --- a run -------------------------------------------------------------------


def _save(path: Path, data: object) -> None:
    """Write to a temporary file, then replace: an interrupted write keeps the old file whole."""

    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(json.dumps(data, indent=2), encoding="utf-8")
    os.replace(temporary, path)


def _is_finished(record: dict[str, Any] | None) -> bool:
    return record is not None and record.get("error") is None and record.get("opinion") is not None


def run_cases(
    cases: Sequence[Case],
    path: Path,
    *,
    set_name: str,
    model: str,
    runs_on: str,
    review: Review,
    commit: str,
    only: str | None = None,
    say: Callable[[str], None] = print,
) -> None:
    """Review every case not finished in ``path``, saving after each."""

    chosen = [case for case in cases if only is None or case.name == only]
    if not chosen:
        raise SystemExit(f"There is no case {only} in the {set_name} set.")

    if path.exists():
        data = json.loads(path.read_text(encoding="utf-8"))
        for field, now in (("set", set_name), ("model", model), ("runs_on", runs_on)):
            if data.get(field) != now:
                raise SystemExit(
                    f"{path} was made with {field} {data.get(field)!r}, not {now!r}. "
                    "A run file continues only with the same set, model and place; "
                    "use another file."
                )
    else:
        data = {"set": set_name, "model": model, "runs_on": runs_on, "commits": [], "cases": {}}

    for case in chosen:
        if _is_finished(data["cases"].get(case.name)):
            say(f"{case.name}: done before")
            continue
        if commit not in data["commits"]:
            data["commits"].append(commit)
        record: dict[str, Any] = {
            "kind": case.kind,
            "bug": case.bug,
            "model": model,
            "seconds": 0.0,
            "error": None,
            "opinion": None,
        }
        started = time.monotonic()
        try:
            change = case.build()
            started = time.monotonic()
            record["opinion"] = review(change).model_dump(mode="json")
        except Exception as error:
            record["error"] = f"{type(error).__name__}: {error}"
        record["seconds"] = round(time.monotonic() - started, 1)
        data["cases"][case.name] = record
        _save(path, data)
        outcome = record["error"] or f"{len(record['opinion']['problems'])} problem(s)"
        say(f"{case.name}: {record['seconds']}s, {outcome}")


def _code_commit() -> str:
    try:
        short = run_git(ROOT, ["rev-parse", "--short", "HEAD"]).strip()
        dirty = run_git(ROOT, ["status", "--porcelain", "--untracked-files=no"]).strip()
    except GitError:
        return "unknown"
    return f"{short}+changes" if dirty else short


def _configured_review() -> tuple[str, str, Review]:
    """The configured review model, the way ``rip review --ask-model`` chooses it."""

    from app.dependencies.providers import get_review_model

    model = get_review_model()
    reviewer = OpinionReviewer(model)

    def review(change: Change) -> Opinion:
        # Nothing in the working tree to compare with: the change is the whole truth.
        last = None
        for item in reviewer.review(change, lambda: set()):
            last = item
        if not isinstance(last, Opinion):
            raise RuntimeError("the review gave no opinion")
        return last

    return model.name, model.runs_on, review


# --- the sample --------------------------------------------------------------


def _load_run(path: Path) -> dict[str, Any]:
    data: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    return data


def _shown(problems: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """What the command shows without ``--all``: not what the second look rejected."""

    return [problem for problem in problems if problem["second_look"] != "rejected"]


def _evenly(items: list[Any], size: int) -> list[Any]:
    if len(items) <= size:
        return items
    return [items[index * len(items) // size] for index in range(size)]


def sample(runs: Sequence[Path], directory: Path, size: int = SAMPLE_SIZE) -> None:
    """Write what a judge needs, hiding the model and the set; never touches the answers."""

    existing = [name for name in (_CASES_FILE, _LINES_FILE, _KEY_FILE) if (directory / name).exists()]
    if existing:
        raise SystemExit(
            f"{directory / existing[0]} already exists. Delete the sample files to draw a new "
            "sample; labels made for the old one would no longer fit. The label files are "
            "never changed here."
        )

    cases: list[dict[str, Any]] = []
    lines: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    for path in runs:
        data = _load_run(path)
        who = (data["set"], data["model"])
        if who in seen:
            raise SystemExit(f"Two run files are for {data['set']} and {data['model']}; give one each.")
        seen.add(who)
        pool: list[dict[str, Any]] = []
        for name, record in data["cases"].items():
            opinion_data = record.get("opinion")
            if opinion_data is None:
                continue
            origin = {"set": data["set"], "model": data["model"], "case": name}
            if record["kind"] in _WITH_A_BUG:
                cases.append(
                    {
                        "origin": origin,
                        "bug": record["bug"],
                        "changes": [
                            {"text": line["text"], "labels": line["labels"]}
                            for line in opinion_data["changes"]
                        ],
                        "problems": [
                            {
                                "text": problem["text"],
                                "fails_when": problem["fails_when"],
                                "labels": problem["labels"],
                            }
                            for problem in _shown(opinion_data["problems"])
                        ],
                    }
                )
            for index, line in enumerate(opinion_data["changes"]):
                if line["status"] == "cited":
                    pool.append(
                        {
                            "origin": {**origin, "index": index},
                            "text": line["text"],
                            "labels": line["labels"],
                            "excerpts": {
                                label: {
                                    "path": opinion_data["excerpts"][label]["path"],
                                    "start_line": opinion_data["excerpts"][label]["start_line"],
                                    "end_line": opinion_data["excerpts"][label]["end_line"],
                                    "text": opinion_data["excerpts"][label]["text"],
                                }
                                for label in line["labels"]
                                if label in opinion_data["excerpts"]
                            },
                        }
                    )
        lines.extend(_evenly(pool, size))

    # Shuffled, so the order does not say which model or set an item came from.
    rng = random.Random(SEED)
    rng.shuffle(cases)
    rng.shuffle(lines)
    key: dict[str, dict[str, Any]] = {"cases": {}, "lines": {}}
    for number, item in enumerate(cases, start=1):
        item["id"] = f"c{number:03d}"
        key["cases"][item["id"]] = item.pop("origin")
    for number, item in enumerate(lines, start=1):
        item["id"] = f"l{number:03d}"
        key["lines"][item["id"]] = item.pop("origin")

    _save(directory / _CASES_FILE, cases)
    _save(directory / _LINES_FILE, lines)
    _save(directory / _KEY_FILE, key)
    print(f"Wrote {len(cases)} cases and {len(lines)} lines to {directory}")
    print(
        f"Answers go in {_CASE_LABELS_FILE} "
        '({"c001": {"change_names_bug": true, "problem_names_bug": false}}) and '
        f'{_LINE_LABELS_FILE} ({{"l001": "correct"}} or "wrong").'
    )


# --- the summary -------------------------------------------------------------


def _read_json(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {}
    data: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    return data


def _of(yes: int, labelled: int, missing: int) -> str:
    if labelled == 0:
        return "not labelled"
    note = f" ({missing} not labelled)" if missing else ""
    return f"{yes} of {labelled}{note}"


def summary(runs: Sequence[Path], directory: Path | None) -> str:
    """The numbers per set and model. Those that need a judge's answer say so when it is missing."""

    key = _read_json(directory / _KEY_FILE) if directory else {}
    case_labels = _read_json(directory / _CASE_LABELS_FILE) if directory else {}
    line_labels = _read_json(directory / _LINE_LABELS_FILE) if directory else {}

    blocks = []
    for path in runs:
        data = _load_run(path)
        who = (data["set"], data["model"])
        blocks.append(_summarize(data, who, key, case_labels, line_labels))
    return "\n\n".join(blocks)


def _summarize(
    data: dict[str, Any],
    who: tuple[str, str],
    key: dict[str, Any],
    case_labels: dict[str, Any],
    line_labels: dict[str, Any],
) -> str:
    records: dict[str, dict[str, Any]] = data["cases"]
    done = {name: record for name, record in records.items() if _is_finished(record)}
    failed = len(records) - len(done)
    out = [f"{data['set']} / {data['model']} ({data['runs_on']})"]
    out.append(f"  changes reviewed: {len(done)}" + (f", failed, to be run again: {failed}" if failed else ""))

    buggy = [name for name, record in done.items() if record["kind"] in _WITH_A_BUG]
    if buggy:
        answers = {
            entry["case"]: case_labels[id_]
            for id_, entry in key.get("cases", {}).items()
            if (entry["set"], entry["model"]) == who and id_ in case_labels
        }
        marked = [
            answers[name]
            for name in buggy
            if name in answers
            and "problem_names_bug" in answers[name]
            and "change_names_bug" in answers[name]
        ]
        missing = len(buggy) - len(marked)
        by_problem = sum(1 for label in marked if label["problem_names_bug"])
        by_either = sum(1 for label in marked if label["problem_names_bug"] or label["change_names_bug"])
        out.append(f"  bug named by a shown problem: {_of(by_problem, len(marked), missing)}")
        out.append(f"  bug named by a shown problem or a line: {_of(by_either, len(marked), missing)}")

    fine = [record for record in done.values() if record["kind"] == "fine"]
    if fine:
        flagged = sum(1 for record in fine if _shown(record["opinion"]["problems"]))
        out.append(f"  fine changes with a shown problem: {flagged} of {len(fine)}")

    external = [record for record in done.values() if record["kind"] == "external"]
    if external:
        shown = sum(len(_shown(record["opinion"]["problems"])) for record in external)
        out.append(
            f"  shown problems per change: {shown / len(external):.2f} ({shown} over {len(external)} changes)"
        )

    lines = [line for record in done.values() for line in record["opinion"]["changes"]]
    cited = sum(1 for line in lines if line["status"] == "cited")
    out.append(f'  "what changed" lines cited: {cited} of {len(lines)}')

    sampled = [id_ for id_, entry in key.get("lines", {}).items() if (entry["set"], entry["model"]) == who]
    marked_lines = [line_labels[id_] for id_ in sampled if line_labels.get(id_) in ("correct", "wrong")]
    correct = sum(1 for label in marked_lines if label == "correct")
    out.append(f"  correct lines: {_of(correct, len(marked_lines), len(sampled) - len(marked_lines))}")

    seconds = [record["seconds"] for record in done.values()]
    if seconds:
        out.append(
            f"  seconds per change: median {statistics.median(seconds):.1f}, slowest {max(seconds):.1f}"
        )
    return "\n".join(out)


# --- the command -------------------------------------------------------------


def main(argv: Sequence[str] | None = None) -> None:
    parser = argparse.ArgumentParser(
        prog="python -m eval.review.opinion",
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    commands = parser.add_subparsers(dest="command", required=True)

    run = commands.add_parser("run", help="ask the review model about every case of a set")
    run.add_argument("--set", required=True, choices=SETS, dest="set_name")
    run.add_argument("--json", required=True, type=Path, dest="json_path")
    run.add_argument("--only", help="run only the case with this name")
    run.add_argument("--repo", type=Path, default=ROOT, help="the repository holding the fix commits")

    drawn = commands.add_parser("sample", help="write the cases and lines a judge labels")
    drawn.add_argument("--runs", required=True, nargs="+", type=Path)
    drawn.add_argument("--dir", required=True, type=Path, dest="directory")
    drawn.add_argument("--size", type=int, default=SAMPLE_SIZE)

    summed = commands.add_parser("summary", help="the numbers per set and model")
    summed.add_argument("--runs", required=True, nargs="+", type=Path)
    summed.add_argument("--dir", type=Path, dest="directory")

    args = parser.parse_args(argv)

    if args.command == "run":
        from app.llm.exceptions import ModelConfigurationError

        cases = cases_for(args.set_name, args.repo)
        try:
            model, runs_on, review = _configured_review()
        except ModelConfigurationError as error:
            print(str(error), file=sys.stderr)
            sys.exit(2)
        print(f"{args.set_name}: {len(cases)} cases with {model} on {runs_on}")
        run_cases(
            cases,
            args.json_path,
            set_name=args.set_name,
            model=model,
            runs_on=runs_on,
            review=review,
            commit=_code_commit(),
            only=args.only,
        )
        print(f"Saved: {args.json_path}")
    elif args.command == "sample":
        sample(args.runs, args.directory, args.size)
    else:
        print(summary(args.runs, args.directory))


if __name__ == "__main__":
    main()
