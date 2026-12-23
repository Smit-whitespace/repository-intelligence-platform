"""Compare the code graph with mypy and the TypeScript compiler.

    cd backend
    python -m eval.graph --root PATH [--node-modules PATH] [--json FILE]

Lists every use that the graph finds in the repository at ``PATH``, and asks
mypy and TypeScript for theirs. TypeScript and the types of packages come from
``PATH/frontend/node_modules`` unless ``--node-modules`` names another folder.
Prints names, paths and numbers, never code. Offline, and writes nothing into
the repository. Exits with 1 if a needed number is missed, else with 2 if a
language could not be measured, else with 0.
"""

import argparse
import json
import sys
import time
from pathlib import Path
from typing import Any, cast

from app.graph.snapshot import Readings, Snapshot, build_snapshot
from app.workspace.service import RepositoryWorkspace
from eval.graph.compare import (
    PYTHON,
    TYPESCRIPT,
    Answer,
    Comparison,
    Language,
    Listed,
    Place,
    RowResult,
    ToolMissing,
    compare,
    listed_uses,
)

_SHOWN = 20


def _read(root: Path) -> Snapshot:
    """The graph of the files that RIP itself would read."""

    # ``texts`` needs neither of the two services, and the folder may be any
    # checkout, not only a registered project.
    workspace = RepositoryWorkspace(
        root=root,
        retrieval_service=cast(Any, None),
        symbol_extractor=cast(Any, None),
    )
    texts: dict[str, str] = {}
    not_read: list[str] = []

    for path, text in workspace.texts():
        if not path:
            print("Not measured: there are more files than RIP can walk.", file=sys.stderr)
            raise SystemExit(2)
        if text is None:
            not_read.append(path)
        else:
            texts[path] = text

    return build_snapshot(texts, Readings(), not_read=not_read)


def ask_oracle(language: Language, listed: Listed, root: Path, node_modules: Path) -> Answer:
    """What mypy or TypeScript finds; raise ``ToolMissing`` without them."""

    if language is TYPESCRIPT:
        from eval.graph.typescript_oracle import typescript_answer

        return typescript_answer(root, listed.files, node_modules)

    try:
        from eval.graph.python_oracle import python_answer
    except ModuleNotFoundError as error:
        if (error.name or "").partition(".")[0] != "mypy":
            raise

        raise ToolMissing("mypy is not installed") from error

    return python_answer(root, listed.files)


def _share(share: float | None, needed: float | None) -> str:
    text = "-" if share is None else f"{share:.2%}"

    return text if needed is None else f"{text} (needs {needed:.0%})"


def _print_rows(rows: tuple[RowResult, ...]) -> None:
    print(f"  {'':<30}{'graph':>7}{'oracle':>7}{'both':>7}  {'precision':<20}recall")

    for item in rows:
        score, row = item.score, item.row
        print(
            f"  {row.name:<30}{score.listed:>7}{score.expected:>7}{score.both:>7}"
            f"  {_share(score.precision, row.needed_precision):<20}"
            f"{_share(score.recall, row.needed_recall):<20}"
            f"{'MISSED' if item.is_missed else ''}".rstrip()
        )

    print("  What each row holds:")

    for item in rows:
        print(f"    {item.row.name}: {item.row.holds}")


def _text(place: Place) -> str:
    (target, name), path, line = place

    return f"{path}:{line} uses {name} of {target}"


def _print_places(title: str, places: tuple[Place, ...]) -> None:
    print(f"  {title}: {len(places)}")

    for place in places[:_SHOWN]:
        print(f"    {_text(place)}")

    if len(places) > _SHOWN:
        print(f"    and {len(places) - _SHOWN} more, all in the file of --json")


def _print(language: Language, listed: Listed, answer: Answer, result: Comparison) -> None:
    print(f"{language.name}: {len(listed.files) - len(result.not_compared)} files compared")
    _print_rows(result.rows)

    unknown = sum(place[1:] in answer.unknown for place in result.wrong)
    _print_places("Listed, but not found by the oracle", result.wrong)
    print(f"  Of these, on objects whose type the oracle does not know: {unknown}")
    _print_places("Found by the oracle, but not listed", result.missed)

    counts = ", ".join(f"{kind}: {count}" for kind, count in sorted(listed.unconfirmed.items()))
    print(f"  Listed uses the oracle cannot confirm, not in the numbers: {counts or 'none'}")
    print(f"  Uses the oracle found of what the graph does not define: {result.not_defined}")

    if result.not_compared:
        print(f"  Files the oracle did not read: {', '.join(result.not_compared)}")


def _saved(listed: Listed, result: Comparison) -> dict[str, object]:
    return {
        "files": len(listed.files) - len(result.not_compared),
        "not_compared": list(result.not_compared),
        "rows": [
            {
                "name": item.row.name,
                "holds": item.row.holds,
                "listed": item.score.listed,
                "oracle": item.score.expected,
                "both": item.score.both,
                "precision": item.score.precision,
                "recall": item.score.recall,
                "needed_precision": item.row.needed_precision,
                "needed_recall": item.row.needed_recall,
                "is_missed": item.is_missed,
            }
            for item in result.rows
        ],
        "unconfirmed": dict(listed.unconfirmed),
        "not_defined": result.not_defined,
        "wrong": [_text(place) for place in result.wrong],
        "missed": [_text(place) for place in result.missed],
    }


def _measure(
    language: Language, snapshot: Snapshot, root: Path, node_modules: Path
) -> tuple[int, dict[str, object]]:
    """Measure and print one language; its exit code and what to save."""

    listed = listed_uses(snapshot, language)

    if not listed.files:
        print(f"{language.name}: no files")

        return 0, {"not_measured": "no files"}

    started = time.monotonic()

    try:
        answer = ask_oracle(language, listed, root, node_modules)

        if listed.places and not answer.places:
            raise ToolMissing("the oracle found no use at all, so something is wrong with it")

    except ToolMissing as error:
        print(f"{language.name}: not measured: {error}")

        return 2, {"not_measured": str(error)}

    result = compare(language, listed, answer)
    _print(language, listed, answer, result)
    print(f"  The oracle took {time.monotonic() - started:.0f} s")

    return int(result.is_missed), _saved(listed, result)


def _print_unread(snapshot: Snapshot) -> None:
    for title, paths in (
        ("Not read by the graph", snapshot.not_read),
        ("Read in part by the graph", snapshot.partly_read),
    ):
        print(f"{title}: {', '.join(paths) or 'none'}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m eval.graph",
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--node-modules", type=Path)
    parser.add_argument("--json", type=Path, dest="json_path")
    args = parser.parse_args(argv)

    root = args.root.resolve()

    if not root.is_dir():
        parser.error(f"--root is not a folder: {args.root}")

    node_modules = (args.node_modules or root / "frontend" / "node_modules").resolve()
    snapshot = _read(root)
    codes: list[int] = []
    saved: dict[str, object] = {}

    for language in (PYTHON, TYPESCRIPT):
        code, saved[language.name] = _measure(language, snapshot, root, node_modules)
        codes.append(code)

    _print_unread(snapshot)

    if args.json_path is not None:
        args.json_path.parent.mkdir(parents=True, exist_ok=True)
        args.json_path.write_text(json.dumps({"languages": saved}, indent=2), encoding="utf-8")
        print(f"Saved: {args.json_path}")

    return 1 if 1 in codes else max(codes)


if __name__ == "__main__":
    raise SystemExit(main())
