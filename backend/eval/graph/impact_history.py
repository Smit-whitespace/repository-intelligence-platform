"""Measure ``rip review --staged --impact`` over a repository's own history.

    cd backend
    python -m eval.graph.impact_history --repo PATH [--limit 100] [--json FILE]

Two questions, for each of the last commits that are no merges:

- **What would the developer have seen?** The commit is staged on top of its
  parent, in a temporary clone, and the real ``staged_impact`` is asked. The
  author had updated everything by then, so most lists should be empty.
- **Would it have found what the author updated?** Each changed file alone is
  put on top of the parent, as if the author had stopped there. The places
  listed are compared with the lines outside that file that the commit changed
  and that have the name of what was removed or has to be called differently.

A line that has such a name need not have been broken, so each one that is not
listed gets a cause, by simple rules that look at names. "Not explained" ones
are printed: read those by hand. Prints names, paths and lines, never code.
Offline, and writes only into its temporary clone.
"""

import argparse
import difflib
import json
import re
import statistics
import tempfile
import time
from collections import Counter
from collections.abc import Iterator
from dataclasses import asdict, dataclass, field
from pathlib import Path, PurePosixPath

from app.graph.call_change import change_for_callers
from app.graph.impact import ChangedFile, Impact, find_impact
from app.graph.removed import dropped_names, removed_definitions
from app.graph.snapshot import LANGUAGES, Readings, build_snapshot
from app.graph.syntax import Definition, FileSyntax, Unreadable
from app.review.git import list_staged, run_git
from app.review.impact import (
    MAX_LINES,
    StagedChange,
    StagedImpact,
    is_source,
    read_change,
    render_impact,
    staged_impact,
)

NO_LIMIT = 3600.0
NOT_EXPLAINED = "not explained"

_WORD = re.compile(r"[\w$]+")
_TEXT = re.compile(r"\"[^\"]*\"|'[^']*'|`[^`]*`|#.*|//.*")


@dataclass(frozen=True)
class Seen:
    """What the developer would have seen for one commit."""

    commit: str
    has_source: bool
    is_empty: bool
    lines: int
    places: int
    seconds: float


@dataclass(frozen=True)
class Place:
    commit: str
    changed: str
    """The file that was changed alone."""
    path: str
    line: int
    cause: str = ""
    """Empty for a listed place; else why it is not listed."""
    is_edited: bool = True
    """Whether the commit changed the place."""

    @property
    def language(self) -> str:
        return "Python" if self.path.endswith(".py") else "TypeScript"


@dataclass
class Result:
    seen: list[Seen] = field(default_factory=list)
    places: list[Place] = field(default_factory=list)
    failed: list[str] = field(default_factory=list)
    longest_alone: int = 0
    """Lines of the longest output for one file alone."""


@dataclass(frozen=True)
class Edits:
    """The old lines of one file that a commit changed."""

    lines: frozenset[int]
    after: frozenset[int]
    """Lines were added right after these."""

    def touch(self, start: int, end: int) -> bool:
        return any(line in self.lines for line in range(start, end + 1)) or any(
            line in self.after for line in range(start, end)
        )


def _edits(old: str, new: str) -> Edits:
    before, after = old.splitlines(), new.splitlines()
    lines: set[int] = set()
    added: set[int] = set()

    for kind, start, end, _, _ in difflib.SequenceMatcher(
        None, before, after, autojunk=False
    ).get_opcodes():
        if kind == "insert":
            added.add(start)
        elif kind != "equal":
            lines.update(range(start + 1, end + 1))

    return Edits(frozenset(lines), frozenset(added))


# --- each changed file alone ----------------------------------------------------


@dataclass(frozen=True)
class _Alone:
    """The parent with one file as the commit has it."""

    commit: str
    file: ChangedFile
    index: dict[str, str]
    impact: Impact
    listed: dict[str, list[tuple[int, int]]]
    """Path -> first and last line of each place listed."""


def _alone(commit: str, change: StagedChange, readings: Readings) -> Iterator[_Alone]:
    staged = change.index.texts
    new_paths = {file.path for file in change.files}
    parent = {path: text for path, text in staged.items() if path not in new_paths} | change.head

    for file in change.files:
        index = {path: text for path, text in parent.items() if path != file.old_path}
        if file.path is not None and file.path in staged:
            index[file.path] = staged[file.path]

        impact = find_impact(
            change.head,
            index,
            [file],
            {},
            readings,
            not_read=change.index.left_out,
            places_per_item=None,
        )
        listed: dict[str, list[tuple[int, int]]] = {}
        # Only to see where a call ends.
        graph = build_snapshot(index, readings) if impact.items else None

        for place in {(p.path, p.line) for item in impact.items for p in item.places}:
            uses = graph.uses_in(place[0]) if graph else ()
            ends = [use.end_line for use in uses if use.line == place[1]]
            listed.setdefault(place[0], []).append((place[1], max(ends, default=place[1])))

        yield _Alone(commit, file, index, impact, listed)


def _syntax(path: str | None, texts: dict[str, str], readings: Readings) -> FileSyntax | None:
    if path is None or path not in texts:
        return None

    for language in LANGUAGES:
        if path.lower().endswith(language.suffixes):
            found = readings.read(path, texts[path], language)
            return None if isinstance(found, Unreadable) else found.syntax

    return None


def _last(name: str) -> str:
    """The word that a use of a definition says."""

    return name.removesuffix(".__init__").rpartition(".")[2]


def _changed_names(
    old: FileSyntax, new: FileSyntax | None, others: list[FileSyntax]
) -> tuple[set[str], set[str]]:
    """What was removed or takes other parameters; and of those, what only an
    optional parameter, or a new type, was added to."""

    names = {_last(item.qualified_name) for item in removed_definitions(old, new)}
    # An import that is gone matters only to who imported the name from here.
    module = PurePosixPath(old.path.removesuffix("/__init__.py")).name.partition(".")[0]
    names |= dropped_names(old, new) & {
        ref.name
        for other in others
        for ref in other.imports
        if ref.name and re.split(r"[./]", ref.module)[-1] == module
    }
    before: dict[str, Definition] = {item.qualified_name: item for item in old.definitions}
    harmless = set()

    for item in new.definitions if new else ():
        known = before.get(item.qualified_name)
        if (
            known is None
            or known.parameters is None
            or item.parameters is None
            or known.parameters == item.parameters
        ):
            continue
        name = _last(item.qualified_name)
        if change_for_callers(known.parameters, item.parameters, old.language) is None:
            harmless.add(name)
        names.add(name)

    return names, harmless


def _cause(
    syntax: FileSyntax, text: str, names: set[str], harmless: set[str], language: str
) -> str:
    """Why a changed line with one of these names is not in the list."""

    own = {_last(item.qualified_name) for item in syntax.definitions}

    if syntax.language != language:
        return "the same word in the other language"
    if names <= own:
        return "a definition of its own with this name"
    if names.isdisjoint(_WORD.findall(_TEXT.sub("", text))):
        return "in a string or a comment"
    if names <= harmless:
        return "the old call still fits"
    return NOT_EXPLAINED


def _compare(
    alone: _Alone, change: StagedChange, edits: dict[str, Edits], readings: Readings
) -> Iterator[Place]:
    """The places listed, and the changed lines that could have been."""

    changed = alone.file.path or alone.file.old_path or ""
    covered: dict[str, set[int]] = {}

    for path, spans in alone.listed.items():
        for start, end in spans:
            is_edited = path in edits and edits[path].touch(start, end)
            covered.setdefault(path, set()).update(range(start, end + 1))
            yield Place(alone.commit, changed, path, start, is_edited=is_edited)

    old = _syntax(alone.file.old_path, change.head, readings)
    if old is None:
        return

    others = {
        path: syntax
        for path in edits
        if path not in (alone.file.old_path, alone.file.path)
        and (syntax := _syntax(path, change.head, readings))
    }
    names, harmless = _changed_names(
        old, _syntax(alone.file.path, alone.index, readings), [*others.values()]
    )

    for path, syntax in others.items():
        lines = change.head[path].splitlines()
        for number in sorted(edits[path].lines):
            text = lines[number - 1]
            found = names.intersection(_WORD.findall(text))
            if found and number not in covered.get(path, ()):
                cause = (
                    "its file is listed, by another line"
                    if path in alone.listed
                    else _cause(syntax, text, found, harmless, old.language)
                )
                yield Place(alone.commit, changed, path, number, cause)


# --- all commits ------------------------------------------------------------------


def _stage(clone: Path, commit: str) -> bool:
    """Stage a commit on top of its parent; False for the first commit."""

    parents = run_git(clone, ["rev-list", "--parents", "-n", "1", commit]).split()[1:]

    if not parents:
        return False

    run_git(clone, ["checkout", "--quiet", "--force", "--detach", commit])
    run_git(clone, ["update-ref", "--no-deref", "HEAD", parents[0]])
    return True


def measure(repo: Path, limit: int, show: int = 0, show_alone: bool = False) -> Result:
    result = Result()
    readings = Readings()
    commits = run_git(
        repo, ["rev-list", "--no-merges", "-n", str(limit), "HEAD"]
    ).split()

    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        clone = Path(folder) / "clone"
        run_git(repo, ["clone", "--quiet", "--shared", "--no-checkout", ".", str(clone)])

        for commit in commits:
            if not _stage(clone, commit):
                continue

            started = time.monotonic()
            impact = staged_impact(clone, readings, NO_LIMIT)
            seconds = time.monotonic() - started
            text = render_impact(impact, show_all=False)
            change = read_change(clone, list_staged(clone))
            places = sum(len(item.places) for item in impact.items)
            result.seen.append(
                Seen(
                    commit[:7],
                    change is not None,
                    not impact.items,
                    len(text.splitlines()),
                    places,
                    seconds,
                )
            )
            if change is None:
                continue
            if impact.items or show > 0:
                show -= 0 if impact.items else 1
                print(f"--- {commit[:7]}\n{text}", flush=True)

            edits = {
                path: _edits(old, change.index.texts.get(path, ""))
                for path, old in change.head.items()
                if is_source(path)
            }
            for alone in _alone(commit[:7], change, readings):
                if alone.impact.items:
                    text = render_impact(StagedImpact(**vars(alone.impact)), show_all=False)
                    result.longest_alone = max(result.longest_alone, len(text.splitlines()))
                    if show_alone:
                        print(f"--- {commit[:7]}, {alone.file.path} alone\n{text}", flush=True)
                if alone.impact.missing:
                    result.failed.append(f"{commit[:7]} {alone.file.path}")
                result.places += _compare(alone, change, edits, readings)

    return result


def _report(result: Result) -> None:
    seen = result.seen
    with_source = [item for item in seen if item.has_source]

    for title, items in (("All commits", seen), ("Those with a source file", with_source)):
        if items:
            empty = sum(item.is_empty for item in items)
            print(f"{title}: {len(items)}, empty lists {empty} ({empty / len(items):.0%})")

    print(
        f"Longest output: {max((item.lines for item in seen), default=0)} lines of {MAX_LINES}; "
        f"for one file alone: {result.longest_alone}"
    )
    if with_source:
        times = [item.seconds for item in with_source]
        print(f"Time, files read before: median {statistics.median(times):.2f} s, "
              f"longest {max(times):.2f} s")

    for language in ("Python", "TypeScript"):
        places = [place for place in result.places if place.language == language]
        listed = [place for place in places if not place.cause]
        causes = Counter(place.cause for place in places if place.cause)
        missed = causes[NOT_EXPLAINED]
        found = sum(place.is_edited for place in listed)
        print(
            f"\n{language}, each file alone: {len(listed)} places listed, "
            f"{found} of them changed by the commit\n"
            f"  found {found} of {found + missed} places changed"
        )
        print("  changed lines with such a name that are not listed:")
        for cause, count in causes.most_common():
            print(f"    {count:4}  {cause}")
        for place in places:
            if place.cause == NOT_EXPLAINED or not place.is_edited:
                what = place.cause or "listed, but the commit did not change it"
                print(f"    {place.commit} {place.changed} -> {place.path}:{place.line}  {what}")

    if result.failed:
        print(f"\nNot measured to the end: {', '.join(result.failed)}")


def main() -> None:
    parser = argparse.ArgumentParser(description=(__doc__ or "").partition("\n")[0])
    parser.add_argument("--repo", type=Path, required=True)
    parser.add_argument("--limit", type=int, default=100)
    parser.add_argument("--show", type=int, default=0, help="also print this many empty lists")
    parser.add_argument(
        "--show-alone", action="store_true", help="print the list of each file alone"
    )
    parser.add_argument("--json", type=Path)
    args = parser.parse_args()
    result = measure(args.repo.resolve(), args.limit, args.show, args.show_alone)
    _report(result)

    if args.json:
        args.json.write_text(json.dumps(asdict(result), indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
