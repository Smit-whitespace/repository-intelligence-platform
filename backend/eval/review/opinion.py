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
import hashlib
import json
import os
import random
import statistics
import sys
import time
from collections import Counter
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any

from app.review.diff import parse_diff
from app.review.git import DIFF_OPTIONS, GitError, StagedPath, run_git
from app.review.opinion.change import CONTEXT_LINES, PROSE_SUFFIXES, build_change
from app.review.opinion.models import Change, LeftOutReason, Opinion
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

Review = Callable[[Change], Opinion]


class NothingToReview(Exception):
    """A change with no parts: no request would be made, so it must not look like a clean review."""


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
        and PurePosixPath(path).suffix.lower() not in PROSE_SUFFIXES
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
        ["diff", f"-U{CONTEXT_LINES}", "-M", "-C", *DIFF_OPTIONS, old, new, "--", *specs],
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
    mixed_code: bool = False,
    say: Callable[[str], None] = print,
) -> None:
    """Review every case not finished in ``path``, saving after each.

    The file keeps how many cases the whole set has, even when ``only`` runs one,
    so every rate can be put over what was expected. It continues only under the
    code commit it was started with, unless ``mixed_code``: results from two
    versions of the code are not one measurement.
    """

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
    data["expected"] = dict(Counter(case.kind for case in cases))

    for case in chosen:
        if _is_finished(data["cases"].get(case.name)):
            say(f"{case.name}: done before")
            continue
        if commit not in data["commits"]:
            if data["commits"] and not mixed_code:
                raise SystemExit(
                    f"{path} was made with the code at {', '.join(data['commits'])}, "
                    f"and this is {commit}. Results from two versions of the code are not "
                    "one measurement: use a new file, or pass --mixed-code to continue anyway."
                )
            data["commits"].append(commit)
        record: dict[str, Any] = {
            "kind": case.kind,
            "commit": commit,
            "parts": 0,
            "bug": case.bug,
            "model": model,
            "seconds": 0.0,
            "error": None,
            "opinion": None,
        }
        started = time.monotonic()
        try:
            change = case.build()
            record["parts"] = len(change.parts)
            if not change.parts:
                raise NothingToReview(
                    "nothing to review: no source change was left to show the model (only tests, prose or files "
                    "the review leaves out)"
                )
            started = time.monotonic()
            record["opinion"] = review(change).model_dump(mode="json")
        except Exception as error:
            record["error"] = (
                str(error) if isinstance(error, NothingToReview) else f"{type(error).__name__}: {error}"
            )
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
    """The problems the measurement counts: those the second look did not reject.

    The command hides every problem unless ``--all`` is given; this is what
    would be shown if only the rejected ones were hidden, which is how the
    rates were defined before problems were hidden by default.
    """

    return [problem for problem in problems if problem["second_look"] != "rejected"]


def _evenly(items: list[Any], size: int) -> list[Any]:
    if len(items) <= size:
        return items
    return [items[index * len(items) // size] for index in range(size)]


def _fingerprint(parts: object) -> str:
    return hashlib.sha256(json.dumps(parts, sort_keys=True).encode("utf-8")).hexdigest()


def _case_fingerprint(name: str, bug: str | None, opinion_data: dict[str, Any]) -> str:
    """What the judge saw of a case: its name, the bug sentence, its "what changed" lines and
    its shown problems, each with the labels it cites.

    A label is for exactly this answer. Another run, or the same case run again,
    gives other text and so another fingerprint.
    """

    return _fingerprint(
        [
            name,
            bug,
            [[line["text"], line["labels"]] for line in opinion_data["changes"]],
            [
                [problem["text"], problem["fails_when"], problem["labels"]]
                for problem in _shown(opinion_data["problems"])
            ],
        ]
    )


def _line_excerpts(opinion_data: dict[str, Any], line: dict[str, Any]) -> dict[str, dict[str, Any]]:
    excerpts = opinion_data["excerpts"]
    return {
        label: {key: excerpts[label][key] for key in ("path", "start_line", "end_line", "text")}
        for label in line["labels"]
        if label in excerpts
    }


def _line_fingerprint(text: str, excerpts: dict[str, dict[str, Any]]) -> str:
    return _fingerprint([text, excerpts])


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
    # Run files of one set and model are one group: the same answer in two runs is
    # judged once, and its label counts for both.
    groups: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for path in runs:
        data = _load_run(path)
        group = groups.setdefault((data["set"], data["model"]), [])
        group.append(data)

    for (set_name, model), datas in groups.items():
        pool: dict[tuple[str, int, str], dict[str, Any]] = {}
        drawn_cases: set[tuple[str, str]] = set()
        for data in datas:
            for name, record in data["cases"].items():
                opinion_data = record.get("opinion")
                if opinion_data is None:
                    continue
                origin = {"set": set_name, "model": model, "case": name}
                if record["kind"] in _WITH_A_BUG:
                    fingerprint = _case_fingerprint(name, record["bug"], opinion_data)
                    if (name, fingerprint) not in drawn_cases:
                        drawn_cases.add((name, fingerprint))
                        cases.append(
                            {
                                "origin": {**origin, "fingerprint": fingerprint},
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
                    if line["status"] != "cited":
                        continue
                    excerpts = _line_excerpts(opinion_data, line)
                    fingerprint = _line_fingerprint(line["text"], excerpts)
                    pool.setdefault(
                        (name, index, fingerprint),
                        {
                            "origin": {**origin, "index": index, "fingerprint": fingerprint},
                            "text": line["text"],
                            "labels": line["labels"],
                            "excerpts": excerpts,
                        },
                    )
        lines.extend(_evenly(list(pool.values()), size))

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
    """One block per run file. Every rate is over the cases the set has, never over the finished ones."""

    records: dict[str, dict[str, Any]] = data["cases"]
    expected = _expected(data)
    total = sum(expected.values())
    done = {name: record for name, record in records.items() if _is_finished(record)}
    failed = len(records) - len(done)
    not_run = total - len(records)

    out = []
    if failed or not_run:
        out.append(f"INCOMPLETE: {len(done)} of {total} reviewed")
    out.append(f"{data['set']} / {data['model']} ({data['runs_on']})")
    out.append(f"  changes reviewed: {len(done)} of {total} (failed: {failed}, not run: {not_run})")

    buggy = sum(expected.get(kind, 0) for kind in _WITH_A_BUG)
    if buggy:
        out.extend(_bug_lines(who, key, case_labels, done, buggy))

    for kind in (FINE, EXTERNAL_KIND):
        if expected.get(kind):
            out.append(_outcomes(kind, expected[kind], records, done))
    external_done = [record for record in done.values() if record["kind"] == EXTERNAL_KIND]
    if expected.get(EXTERNAL_KIND):
        shown = sum(len(_shown(record["opinion"]["problems"])) for record in external_done)
        count = expected[EXTERNAL_KIND]
        out.append(f"  shown problems per change: {shown / count:.2f} ({shown} over {count} changes)")

    partly = sum(1 for record in done.values() if _partly_reviewed(record))
    out.append(
        f"  changes only partly reviewed (a file left out, for example over the size limit): {partly}"
    )

    lines = [line for record in done.values() for line in record["opinion"]["changes"]]
    cited = sum(1 for line in lines if line["status"] == "cited")
    out.append(f'  "what changed" lines cited: {cited} of {len(lines)} (in the reviews done)')

    # A line's label is for the line and excerpts the judge saw: a run that gave other text has no label.
    given = {}
    for name, record in done.items():
        opinion_data = record["opinion"]
        for index, line in enumerate(opinion_data["changes"]):
            if line["status"] == "cited":
                given[(name, index)] = _line_fingerprint(line["text"], _line_excerpts(opinion_data, line))
    sampled = [
        id_
        for id_, entry in key.get("lines", {}).items()
        if (entry["set"], entry["model"]) == who
        and entry.get("fingerprint") is not None
        and given.get((entry["case"], entry.get("index"))) == entry.get("fingerprint")
    ]
    marked_lines = [line_labels[id_] for id_ in sampled if line_labels.get(id_) in ("correct", "wrong")]
    correct = sum(1 for label in marked_lines if label == "correct")
    out.append(f"  correct lines: {_of(correct, len(marked_lines), len(sampled) - len(marked_lines))}")

    # A change that made no request tells nothing about how long a review takes.
    timed = [record["seconds"] for record in done.values() if record.get("parts", 1) > 0]
    if timed:
        out.append(
            f"  seconds per change: median {statistics.median(timed):.1f}, "
            f"slowest {max(timed):.1f} ({len(timed)} changes)"
        )
    return "\n".join(out)


def _expected(data: dict[str, Any]) -> dict[str, int]:
    """How many cases of each kind the set has; for an old file, at least what it holds."""

    held = Counter(record["kind"] for record in data["cases"].values())
    stored: dict[str, int] = data.get("expected") or {}
    return {kind: max(stored.get(kind, 0), held.get(kind, 0)) for kind in {*stored, *held}}


def _unreadable(record: dict[str, Any]) -> bool:
    return any(item["reason"] == LeftOutReason.UNREADABLE.value for item in record["opinion"]["left_out"])


def _partly_reviewed(record: dict[str, Any]) -> bool:
    """Files were left out for a reason of the change itself, such as the size limit."""

    return any(item["reason"] != LeftOutReason.UNREADABLE.value for item in record["opinion"]["left_out"])


def _bug_lines(
    who: tuple[str, str],
    key: dict[str, Any],
    case_labels: dict[str, Any],
    done: dict[str, dict[str, Any]],
    buggy: int,
) -> list[str]:
    """How often the bug is named, over every buggy change the set has.

    A change that failed or was never run named nothing, so it is a miss. A
    review that could not be read in part still counts when a judged line names the bug.
    """

    reviewed = [name for name, record in done.items() if record["kind"] in _WITH_A_BUG]
    # A label is for the answer the judge saw: the same case run again has another fingerprint.
    fingerprints = {name: _case_fingerprint(name, done[name]["bug"], done[name]["opinion"]) for name in reviewed}
    answers = {
        entry["case"]: case_labels[id_]
        for id_, entry in key.get("cases", {}).items()
        if (entry["set"], entry["model"]) == who
        and id_ in case_labels
        and entry.get("fingerprint") is not None
        and fingerprints.get(entry["case"]) == entry.get("fingerprint")
    }
    marked = []
    for name in reviewed:
        label = answers.get(name, {})
        if "problem_names_bug" in label and "change_names_bug" in label:
            opinion_data = done[name]["opinion"]
            # A judge cannot find the bug in a part that shows nothing.
            marked.append(
                {
                    "change_names_bug": bool(label["change_names_bug"]) and bool(opinion_data["changes"]),
                    "problem_names_bug": bool(label["problem_names_bug"])
                    and bool(_shown(opinion_data["problems"])),
                }
            )
    missing = len(reviewed) - len(marked)
    rates = (
        ('named in a "what changed" line', sum(1 for label in marked if label["change_names_bug"])),
        ("named in a shown problem", sum(1 for label in marked if label["problem_names_bug"])),
        (
            "named in either",
            sum(1 for label in marked if label["problem_names_bug"] or label["change_names_bug"]),
        ),
    )
    if reviewed and not marked:
        return [f"  bug {what}: not labelled" for what, _ in rates]
    return [f"  bug {what}: {yes} of {buggy}" + (f" ({missing} not labelled)" if missing else "") for what, yes in rates]


def _outcomes(
    kind: str,
    count: int,
    records: dict[str, dict[str, Any]],
    done: dict[str, dict[str, Any]],
) -> str:
    """Where each change of a kind ends up: exactly one of five, adding up to the set."""

    shown = quiet = unclear = 0
    for record in done.values():
        if record["kind"] != kind:
            continue
        if _shown(record["opinion"]["problems"]):
            shown += 1
        elif _unreadable(record):
            unclear += 1
        else:
            quiet += 1
    failed = sum(1 for name, record in records.items() if record["kind"] == kind and name not in done)
    not_run = count - shown - quiet - unclear - failed
    return (
        f"  {kind} changes ({count}): shown problem {shown}, no problem {quiet}, "
        f"no clear answer {unclear}, failed {failed}, not run {not_run}"
    )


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
    run.add_argument(
        "--mixed-code",
        action="store_true",
        help="continue a file that was started under another version of the code",
    )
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
            mixed_code=args.mixed_code,
        )
        print(f"Saved: {args.json_path}")
    elif args.command == "sample":
        sample(args.runs, args.directory, args.size)
    else:
        print(summary(args.runs, args.directory))


if __name__ == "__main__":
    main()
