"""Measure how long the pre-commit check takes, with and without import rules.

    cd backend
    python -m eval.review.timing --baseline PATH [--runs N] [--files N]

``PATH`` holds an older version of this repository to compare with, for example
from ``git archive <commit> | tar -x -C PATH``. The whole command is timed, from
starting Python to its exit, on the same staged change of Python and TypeScript
files, half of each, in temporary clones of this repository. This code is compared
with the older version four times: without a rules file and with this repository's
own, each with nothing removed and with one definition removed in each language that
about 15 to 20 other files name. The change holds one import in each language that
the rules forbid, and the removed names are still imported, which proves that the
checks ran. The versions take turns and swap places each round, so that
other work on the computer slows them all alike. Offline.
"""

import argparse
import os
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[2]
RULES_FILE = "rip-rules.toml"


@dataclass(frozen=True)
class Language:
    folder: str
    endings: tuple[str, ...]
    added: str
    forbidden_in: str
    forbidden: str
    """An import that this repository's rules forbid in ``forbidden_in``."""
    removed_from: str
    definition: str
    """The start of a definition that many files import, renamed to remove it."""
    replacement: str


LANGUAGES = (
    Language(
        "backend/app",
        (".py",),
        "from app.core.version import *  # timing",
        "backend/app/chat/models.py",
        "from app.indexing.indexer import *",
        "backend/app/core/security/secret_files.py",
        "def is_secret_like_name(",
        "def looks_secret(",
    ),
    Language(
        "frontend/src",
        (".ts", ".tsx"),
        'import { cn as timing } from "@/lib/utils/cn";',
        "frontend/src/components/ui/Badge.tsx",
        'import { ChatPage } from "@/features/chat/ChatPage";',
        "frontend/src/lib/utils/cn.ts",
        "export function cn(",
        "export function classes(",
    ),
)

NO_RULES_LIMIT = 0.030
RULES_LIMIT = 0.5
"""With a rules file, something removed, or both."""


@dataclass(frozen=True)
class Version:
    name: str
    backend: Path
    """The folder that holds the ``app`` package to run."""
    repo: Path
    has_rules: bool = False
    has_removed: bool = False


def _git(repo: Path, *args: str) -> None:
    settings = (
        "-c", "user.name=timing",
        "-c", "user.email=timing@example.com",
        "-c", "commit.gpgsign=false",
        "-c", f"core.hooksPath={repo / '.git' / 'no-hooks'}",
    )  # fmt: skip
    subprocess.run(["git", *settings, *args], cwd=repo, check=True, capture_output=True)


def staged_clone(folder: Path, *, rules: bool, files: int, removed: bool = False) -> Path:
    """A clone of this repository with ``files`` changed files staged."""

    source = BACKEND.parent
    _git(source, "clone", "-q", "--no-hardlinks", str(source), str(folder))

    if rules:
        shutil.copyfile(source / RULES_FILE, folder / RULES_FILE)
    else:
        (folder / RULES_FILE).unlink(missing_ok=True)

    _git(folder, "add", "-A")
    _git(folder, "commit", "-q", "--allow-empty", "-m", "start")

    for language in LANGUAGES:
        # Of the files, one is the one that loses a definition.
        _change(folder, language, files // len(LANGUAGES) - removed)
        if removed:
            _remove(folder, language)

    _git(folder, "add", "-A")
    return folder


def _change(folder: Path, language: Language, files: int) -> None:
    """Change files spread over the application, the same ones in every clone."""

    forbidden = folder / language.forbidden_in
    others = sorted(
        path
        for path in (folder / language.folder).rglob("*")
        if path.suffix in language.endings and path != forbidden
    )
    for path in [forbidden, *others[:: len(others) // files][: files - 1]]:
        with path.open("a", encoding="utf-8", newline="\n") as file:
            file.write(f"\n{language.added}\n")
            if path == forbidden:
                file.write(f"{language.forbidden}\n")


def _remove(folder: Path, language: Language) -> None:
    path = folder / language.removed_from
    text = path.read_text(encoding="utf-8")

    if text.count(language.definition) != 1:
        raise SystemExit(f"{language.removed_from} no longer has {language.definition}")
    path.write_text(
        text.replace(language.definition, language.replacement), encoding="utf-8", newline="\n"
    )


def _command(version: Version, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, *args],
        cwd=version.repo,
        env={**os.environ, "PYTHONPATH": str(version.backend)},
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=True,
    )


def _check_import(version: Version) -> None:
    """Stop if Python would run another copy of ``app`` than the one to time."""

    found = Path(_command(version, "-c", "import app; print(app.__file__)").stdout.strip())

    if not found.resolve().is_relative_to(version.backend.resolve()):
        raise SystemExit(f"{version.name}: Python loads {found}, not {version.backend}")


def _run(version: Version) -> float:
    started = time.perf_counter()
    result = _command(version, "-m", "app.cli", "review", "--staged")
    seconds = time.perf_counter() - started

    if "Did not run" in result.stdout:
        raise SystemExit(f"{version.name}: a check did not run\n{result.stdout}")
    for language in LANGUAGES:
        if (f"RIP-B1  {language.forbidden_in}:" in result.stdout) != version.has_rules:
            raise SystemExit(
                f"{version.name}: the rules were not applied as expected\n{result.stdout}"
            )
        found = f"which this commit removes from {language.removed_from}" in result.stdout
        if found != version.has_removed:
            raise SystemExit(f"{version.name}: RIP-G1 did not run as expected\n{result.stdout}")
    return seconds


def measure(versions: list[Version], runs: int) -> dict[str, list[float]]:
    for version in versions:
        _check_import(version)
        _run(version)  # writes the compiled files, which later runs reuse

    times: dict[str, list[float]] = {version.name: [] for version in versions}
    for number in range(runs):
        first = number % len(versions)
        for version in [*versions[first:], *versions[:first]]:
            times[version.name].append(_run(version))
    return times


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Time the pre-commit check.")
    parser.add_argument("--baseline", type=Path, required=True)
    parser.add_argument("--runs", type=int, default=20)
    parser.add_argument("--files", type=int, default=20)
    args = parser.parse_args(argv)

    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as name:
        folder = Path(name)
        clones = {
            (rules, removed): staged_clone(
                folder / f"{rules}-{removed}", rules=rules, files=args.files, removed=removed
            )
            for rules in (False, True)
            for removed in (False, True)
        }
        before = Version(
            "older code, no rules file", args.baseline.resolve() / "backend", clones[False, False]
        )
        now = [
            Version(
                f"{'with rules' if rules else 'no rules'}, "
                f"{'names' if removed else 'nothing'} removed",
                BACKEND,
                clone,
                rules,
                removed,
            )
            for (rules, removed), clone in clones.items()
        ]
        times = measure([before, *now], args.runs)

    print(f"{args.files} staged files, half Python and half TypeScript, {args.runs} runs each, in ms")
    print(f"  {'':<28}{'median':>8}{'middle half':>14}{'range':>14}")
    for name, seconds in times.items():
        low, _, high = statistics.quantiles(seconds, n=4)
        half = f"{low * 1000:.0f}-{high * 1000:.0f}"
        spread = f"{min(seconds) * 1000:.0f}-{max(seconds) * 1000:.0f}"
        print(f"  {name:<28}{statistics.median(seconds) * 1000:>8.0f}{half:>14}{spread:>14}")

    missed = False
    for later in now:
        limit = RULES_LIMIT if later.has_rules or later.has_removed else NO_RULES_LIMIT
        more = statistics.median(times[later.name]) - statistics.median(times[before.name])
        missed = missed or more > limit
        print(
            f"  {later.name}: {more * 1000:+.0f} ms against {before.name}, "
            f"limit {limit * 1000:.0f} ms: {'missed' if more > limit else 'met'}"
        )
    return 1 if missed else 0


if __name__ == "__main__":
    raise SystemExit(main())
