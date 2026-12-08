"""Measure how often the cited code really supports its sentence.

    cd backend
    python -m eval.citations sample --answers <answers run.json> [--answers ...]
        --root <snapshot> [--dir .eval-runs/sprint-18/support]
    python -m eval.citations label [--dir ...]
    python -m eval.citations report [--dir ...]

"Cited" only says that the lines an answer points at exist word for word; it
never says the sentence is true. This measures the second part: Claude labels
a sample of (sentence, cited code) pairs as supports or does not support, and
the owner checks a smaller part of them blind, so the numbers can be trusted
only as far as the two agree.

``sample`` draws ``SAMPLE_PER_MODEL`` cited claims per answers run file. One
model answer can get stuck and repeat itself (a real run had one answer with
149 of 282 claims), and a plain draw over all claims would then be mostly that
answer. So at most ``MAX_PER_ANSWER`` claims are taken from each answer first,
with the same seed, and the draw is made from those.
"""

import argparse
import json
import os
import random
import sys
from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, TextIO, cast

from app.citations.claims import without_labels
from app.system.eval_runs import EVAL_RUNS_DIR
from app.workspace.exceptions import WorkspaceError
from app.workspace.service import RepositoryWorkspace
from eval.runs import default_run_path, run_record

SAMPLE_PER_MODEL = 50
OWNER_PER_MODEL = 15
MAX_PER_ANSWER = 3
MAX_DISAGREEMENTS = 6
SEED = 18

SUPPORTS = "supports"
DOES_NOT_SUPPORT = "does_not_support"

DEFAULT_DIRECTORY = EVAL_RUNS_DIR / "sprint-18" / "support"

_RULE = "=" * 72
_THIN = "-" * 72


def sample(
    directory: Path,
    answers: Sequence[Path],
    root: Path,
) -> None:
    """Draw the claims to label and write ``sample.json`` into ``directory``."""

    target = directory / "sample.json"

    if target.exists():
        raise SystemExit(
            f"{target} already exists. Delete it to draw a new sample; labels "
            "made for the old one would no longer fit.",
        )

    workspace = _open_snapshot(root)
    items: list[dict[str, Any]] = []
    seen_models: set[str] = set()

    for run_index, path in enumerate(answers):
        data = json.loads(path.read_text(encoding="utf-8"))
        model = data.get("model") or path.stem

        if model in seen_models:
            raise SystemExit(f"Two run files are for the model {model}; give one each.")

        seen_models.add(model)

        taken, skipped = _draw(data.get("answers", []), run_index, model, workspace)

        if skipped:
            print(
                f"{model}: skipped {skipped} claims whose cited code could not be "
                "read in full from the snapshot.",
            )

        if len(taken) < SAMPLE_PER_MODEL:
            print(
                f"{model}: only {len(taken)} cited claims could be used "
                f"(wanted {SAMPLE_PER_MODEL}); took all of them.",
            )

        items.extend(taken)

    directory.mkdir(parents=True, exist_ok=True)
    _save(target, items)

    print(f"Wrote {len(items)} claims to {target}")


def _save(
    path: Path,
    data: object,
) -> None:
    """Write JSON so that an interrupted write leaves the old file whole.

    ``write_text`` empties the file first; a kill in the middle would lose
    every label made so far.
    """

    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(json.dumps(data, indent=2), encoding="utf-8")
    os.replace(temporary, path)


def _open_snapshot(
    root: Path,
) -> RepositoryWorkspace:
    # read_file needs neither the retrieval service nor the symbol extractor,
    # and a snapshot is a plain folder that is not registered as a project.
    return RepositoryWorkspace(
        root=root.resolve(),
        retrieval_service=cast(Any, None),
        symbol_extractor=cast(Any, None),
    )


def _draw(
    answers: list[dict[str, Any]],
    run_index: int,
    model: str,
    workspace: RepositoryWorkspace,
) -> tuple[list[dict[str, Any]], int]:
    """The claims to label, and how many were skipped because their code was incomplete."""

    rng = random.Random(SEED)

    pool: list[tuple[int, int, dict[str, Any]]] = []

    for answer_index, answer in enumerate(answers):
        cited = [
            (answer_index, claim_index, claim)
            for claim_index, claim in enumerate(answer.get("claims", []))
            if claim.get("status") == "cited"
        ]

        if len(cited) > MAX_PER_ANSWER:
            cited = sorted(rng.sample(cited, MAX_PER_ANSWER), key=lambda c: c[1])

        pool.extend(cited)

    rng.shuffle(pool)

    taken: list[dict[str, Any]] = []
    skipped = 0

    for answer_index, claim_index, claim in pool:
        if len(taken) == SAMPLE_PER_MODEL:
            break

        answer = answers[answer_index]
        code = _code(claim, answer.get("excerpts", {}), workspace)

        # Without all of its code a claim cannot be judged fairly.
        if not code:
            skipped += 1
            continue

        taken.append(
            {
                "id": f"r{run_index}-a{answer_index}-c{claim_index}",
                "model": model,
                "question": answer.get("query", ""),
                "claim": without_labels(claim["text"]).strip(),
                "code": code,
            },
        )

    return taken, skipped


def _code(
    claim: dict[str, Any],
    excerpts: dict[str, Any],
    workspace: RepositoryWorkspace,
) -> list[dict[str, Any]]:
    """The lines the claim cites, read from the snapshot; stale excerpts are left out."""

    code: list[dict[str, Any]] = []

    for name in dict.fromkeys(claim.get("labels", [])):
        excerpt = excerpts.get(name)

        if not excerpt or excerpt.get("status") != "valid":
            continue

        path, start, end = excerpt.get("path"), excerpt.get("start_line"), excerpt.get("end_line")

        # Judging a claim on part of its code could wrongly call it unsupported.
        if not isinstance(path, str) or not isinstance(start, int) or not isinstance(end, int):
            return []

        try:
            read = workspace.read_file(path, start, end)
        except (WorkspaceError, OSError):
            return []

        if read.truncated or (read.start_line, read.end_line) != (start, end):
            return []

        piece = {"path": path, "start_line": start, "end_line": end, "text": read.content}

        if piece not in code:
            code.append(piece)

    return code


def _owner_ids(
    items: list[dict[str, Any]],
) -> list[str]:
    """The claims the owner checks, in the order they are shown.

    The same ones every time, so ``label`` can resume. The order is mixed over
    models, so the position gives nothing away.
    """

    rng = random.Random(SEED)
    chosen: list[str] = []

    for model in dict.fromkeys(item["model"] for item in items):
        ids = sorted(item["id"] for item in items if item["model"] == model)
        chosen.extend(rng.sample(ids, min(OWNER_PER_MODEL, len(ids))))

    rng.shuffle(chosen)

    return chosen


def _write(
    out: TextIO,
    text: str,
) -> None:
    """Write a line, replacing what the console cannot show instead of failing."""

    encoding = getattr(out, "encoding", None) or "utf-8"

    out.write(text.encode(encoding, errors="replace").decode(encoding, errors="replace") + "\n")
    out.flush()


def _show(
    out: TextIO,
    item: dict[str, Any],
    position: int,
    total: int,
) -> None:
    _write(out, "")
    _write(out, _RULE)
    _write(out, f"[{position} of {total}]")
    _write(out, _RULE)
    _write(out, "QUESTION")
    _write(out, item["question"])
    _write(out, _THIN)
    _write(out, "SENTENCE")
    _write(out, item["claim"])
    _write(out, _THIN)
    _write(out, "CODE IT POINTS AT")

    for piece in item["code"]:
        _write(out, "")
        _write(out, f"{piece['path']}:{piece['start_line']}-{piece['end_line']}")

        for number, line in enumerate(piece["text"].splitlines(), start=piece["start_line"]):
            _write(out, f"{number:>4} | {line}")

    _write(out, _THIN)
    _write(out, "Does this code support the sentence?")


def label(
    directory: Path,
    ask: Callable[[str], str] = input,
    out: TextIO | None = None,
) -> None:
    """Show the owner their claims one at a time and save each answer at once.

    Neither the model nor Claude's label is shown, and ``claude.json`` is never
    read here. What is already in ``owner.json`` is skipped, so a stopped
    session resumes where it left off.
    """

    out = out or sys.stdout
    items = json.loads((directory / "sample.json").read_text(encoding="utf-8"))
    by_id = {item["id"]: item for item in items}
    order = _owner_ids(items)

    path = directory / "owner.json"
    owner: dict[str, str] = (
        json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    )

    for position, id_ in enumerate(order, start=1):
        if id_ in owner:
            continue

        _show(out, by_id[id_], position, len(order))

        while True:
            try:
                key = ask("[y] supports  [n] does not support  [q] stop and save > ")
            except EOFError:
                key = "q"

            key = key.strip().lower()

            if key in ("y", "n", "q"):
                break

            _write(out, "Please type y, n or q.")

        if key == "q":
            _write(out, f"Stopped. {len(owner)} of {len(order)} labelled; run label again to go on.")
            return

        owner[id_] = SUPPORTS if key == "y" else DOES_NOT_SUPPORT
        _save(path, owner)

    _write(out, f"All {len(order)} labelled. Thank you.")


def report(
    directory: Path,
    runs_directory: Path = EVAL_RUNS_DIR,
) -> bool:
    """Print the result per model and save it, unless the owner disagrees too often.

    Returns whether anything was saved.
    """

    items = json.loads((directory / "sample.json").read_text(encoding="utf-8"))
    claude = _read_labels(directory / "claude.json")
    owner = _read_labels(directory / "owner.json")
    owner_ids = _owner_ids(items)

    missing = [item["id"] for item in items if item["id"] not in claude]
    missing_owner = [id_ for id_ in owner_ids if id_ not in owner]

    if missing or missing_owner:
        raise SystemExit(
            f"Labels are missing: {len(missing)} of {len(items)} from Claude "
            f"(claude.json), {len(missing_owner)} of {len(owner_ids)} from the "
            "owner (owner.json). Nothing was reported.",
        )

    models = list(dict.fromkeys(item["model"] for item in items))
    model_of = {item["id"]: item["model"] for item in items}
    disagreed = [id_ for id_ in owner_ids if owner[id_] != claude[id_]]

    results: dict[str, dict[str, float | int]] = {}

    for model in models:
        ids = [item["id"] for item in items if item["model"] == model]
        checked = [id_ for id_ in owner_ids if model_of[id_] == model]
        unsupported = sum(claude[id_] == DOES_NOT_SUPPORT for id_ in ids)

        results[model] = {
            "unsupported": unsupported / len(ids),
            "labelled": len(ids),
            "owner_checked": len(checked),
            "owner_disagreed": sum(model_of[id_] == model for id_ in disagreed),
        }

        print(
            f"{model}: {results[model]['unsupported']:.0%} of {len(ids)} cited claims "
            f"are not supported by the cited code (owner checked {len(checked)}, "
            f"disagreed on {results[model]['owner_disagreed']})",
        )

    print(f"The owner disagreed with Claude on {len(disagreed)} of {len(owner_ids)}.")

    if len(disagreed) > MAX_DISAGREEMENTS:
        print(
            f"Not published: more than {MAX_DISAGREEMENTS} disagreements, so Claude's "
            "labels cannot be trusted. Nothing was saved.",
        )

        return False

    now = datetime.now(UTC)

    for model, summary in results.items():
        path = default_run_path("citations", now=now, directory=runs_directory)
        path.write_text(
            json.dumps(
                run_record("citations", summary, set_name="support sample", model=model, now=now),
                indent=2,
            ),
            encoding="utf-8",
        )
        print(f"Saved: {path}")

    return True


def _read_labels(
    path: Path,
) -> dict[str, str]:
    if not path.exists():
        raise SystemExit(f"{path} does not exist yet.")

    labels = json.loads(path.read_text(encoding="utf-8"))

    # A typo such as "unsupported" must not count as a label of either kind.
    for id_, value in labels.items():
        if value not in (SUPPORTS, DOES_NOT_SUPPORT):
            raise SystemExit(
                f"{path.name}: {id_} is labelled {value!r}; "
                f"it must be {SUPPORTS!r} or {DOES_NOT_SUPPORT!r}.",
            )

    return cast(dict[str, str], labels)


def main(
    argv: Sequence[str] | None = None,
) -> None:
    parser = argparse.ArgumentParser(
        prog="python -m eval.citations",
        description=__doc__.split("\n\n")[0],  # type: ignore[union-attr]
    )

    commands = parser.add_subparsers(dest="command", required=True)

    for name in ("sample", "label", "report"):
        command = commands.add_parser(name)
        command.add_argument(
            "--dir",
            type=Path,
            default=DEFAULT_DIRECTORY,
            help="Where sample.json, claude.json and owner.json live.",
        )

        if name == "sample":
            command.add_argument("--answers", type=Path, action="append", required=True)
            command.add_argument("--root", type=Path, required=True)

        if name == "report":
            command.add_argument(
                "--runs-dir",
                type=Path,
                default=EVAL_RUNS_DIR,
                help="Where the published runs are saved for Settings.",
            )

    args = parser.parse_args(argv)

    # A console that is not UTF-8 must not stop the run on a character it cannot show.
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)

        if reconfigure is not None:
            reconfigure(errors="replace")

    if args.command == "sample":
        sample(args.dir, args.answers, args.root)
    elif args.command == "label":
        label(args.dir)
    else:
        report(args.dir, args.runs_dir)


if __name__ == "__main__":
    main()
