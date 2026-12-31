"""The review engine: gather the staged changes, run every check, apply notes.

``review_parsed`` is pure (no git) so measurements can reuse it;
``review_staged`` gathers its inputs from git.
"""

import time
from collections.abc import Callable, Collection
from pathlib import Path, PurePosixPath
from typing import NamedTuple

from app.core.security.secret_files import is_example_name, is_secret_like_name
from app.review.acceptance import AcceptanceNote, parse_notes
from app.review.diff import FileDiff, Hunk, parse_diff
from app.review.git import (
    GitError,
    StagedPath,
    list_staged,
    read_staged_file,
    repo_root,
    staged_diff,
)
from app.review.import_rules import CHECK_NAME as IMPORT_RULES
from app.review.import_rules import RuleCheck, check_import_rules
from app.review.index_files import indexed_paths
from app.review.keys import check_ordinary_keys
from app.review.models import Finding
from app.review.paths import (
    classify_path,
    is_generated_path,
    is_long_line,
    long_added_lines,
)
from app.review.removed_names import CHECK_NAME as REMOVED_NAMES
from app.review.removed_names import RemovedCheck, check_removed_names
from app.review.report import NotRun, ReviewedFinding, ReviewReport
from app.review.secrets import (
    check_example_values,
    check_secret_files,
    check_test_secrets,
)
from app.review.source_files import Sources
from app.review.values import secret_values
from app.review.weakening import check_weakening


_NOTED_ANYWHERE = frozenset({"RIP-S4", "RIP-B1"})
"""Checks whose findings a note can accept in files the other checks skip."""


def run_check[T](
    name: str, check: Callable[[], T], not_run: list[NotRun], default: T
) -> T:
    """Run one check. If it fails, note that under ``name`` and return ``default``.

    Only the exception's type is kept: its message could quote the staged code.
    """

    try:
        return check()
    except Exception as error:
        if all(item.check != name for item in not_run):
            not_run.append(NotRun(name, type(error).__name__))
        return default


def review_staged(repo: Path, *, block: bool, accept_reviewed: bool) -> ReviewReport:
    """Review the staged changes.

    Staged secret files are found from the paths alone, before git is asked for
    anything else. From then on no failure leaves this function: a check that
    fails is listed in ``not_run``, so it can never hide a secret file.
    """

    started = time.perf_counter()
    root = repo_root(repo)
    staged = list_staged(root)
    secret_files = check_secret_files(staged)

    not_run: list[NotRun] = []
    files = run_check(
        "reading the change", lambda: parse_diff(staged_diff(root, staged)), not_run, None
    )
    with Sources(root, staged) as sources:
        example_values: dict[str, str] = run_check(
            "secrets in tests", lambda: _example_values(root, staged, sources), not_run, {}
        )
        rules = run_check(
            IMPORT_RULES,
            lambda: check_import_rules(root, staged, files or [], sources),
            not_run,
            RuleCheck(),
        )
        not_run += rules.not_run
        removed = run_check(
            REMOVED_NAMES,
            lambda: check_removed_names(root, staged, files or [], sources),
            not_run,
            RemovedCheck(),
        )
        not_run += removed.not_run
    return _review(
        secret_files,
        files or [],
        # Nothing was checked if the change could not be read.
        staged if files is not None else [],
        example_values,
        not_run,
        rules,
        removed,
        block=block,
        accept_reviewed=accept_reviewed,
        seconds=time.perf_counter() - started,
    )


def review_parsed(
    files: list[FileDiff],
    staged: list[StagedPath],
    example_values: dict[str, str],
    *,
    block: bool,
    accept_reviewed: bool,
    seconds: float = 0.0,
) -> ReviewReport:
    return _review(
        check_secret_files(staged),
        files,
        staged,
        example_values,
        [],
        RuleCheck(),
        RemovedCheck(),
        block=block,
        accept_reviewed=accept_reviewed,
        seconds=seconds,
    )


def _review(
    secret_files: list[Finding],
    files: list[FileDiff],
    staged: list[StagedPath],
    example_values: dict[str, str],
    not_run: list[NotRun],
    rules: RuleCheck,
    removed: RemovedCheck,
    *,
    block: bool,
    accept_reviewed: bool,
    seconds: float,
) -> ReviewReport:
    findings = [
        *secret_files,
        *_line_findings(files, example_values, not_run),
        *rules.findings,
        *removed.findings,
    ]
    # If the notes cannot be read, nothing counts as accepted.
    reviewed, valid_notes = run_check(
        "acceptance notes",
        lambda: _apply_notes(findings, files, block=block, accept_reviewed=accept_reviewed),
        not_run,
        ([_reviewed(finding, None, block, accept_reviewed) for finding in findings], 0),
    )
    counts = run_check(
        "file counts", lambda: _count(files, staged, rules.judged),
        not_run,
        _Counts(0, {}, {}, (), 0, (), 0, (), ()),
    )
    return ReviewReport(
        findings=tuple(reviewed),
        checked_files=counts.checked,
        changed_lines=counts.changed_lines,
        not_checked=counts.not_checked,
        not_read=counts.not_read,
        generated=counts.generated,
        long_lines=counts.long_lines,
        keys_only_tests=counts.keys_only_tests,
        import_rules_and_keys=counts.import_rules_and_keys,
        import_rules_only=counts.import_rules_only,
        not_run=tuple(not_run),
        not_followed=tuple(rules.not_followed),
        names_not_compared=tuple(removed.not_read),
        notes=valid_notes,
        seconds=seconds,
        blocking_requested=block,
    )


def _line_findings(
    files: list[FileDiff], example_values: dict[str, str], not_run: list[NotRun]
) -> list[Finding]:
    """What the checks find that look at the changed lines alone."""

    nothing: list[Finding] = []
    return [
        *run_check(
            "example files", lambda: check_example_values(files), not_run, nothing
        ),
        *run_check(
            "secrets in tests",
            lambda: check_test_secrets(files, example_values),
            not_run,
            nothing,
        ),
        *run_check(
            "keys in ordinary files",
            lambda: check_ordinary_keys(files),
            not_run,
            nothing,
        ),
        *run_check(
            "weakened tests and errors",
            lambda: check_weakening(
                files, commit_changes_non_test_code=_changes_non_test_code(files)
            ),
            not_run,
            nothing,
        ),
    ]


def _apply_notes(
    findings: list[Finding], files: list[FileDiff], *, block: bool, accept_reviewed: bool
) -> tuple[list[ReviewedFinding], int]:
    """Match findings to acceptance notes; also returns the number of valid notes.

    Invalid notes, and notes that match nothing, are added as findings, but
    only in files the older checks look at. Elsewhere they are ignored, so
    documentation can quote the syntax."""

    findings = list(findings)
    notes_by_path: dict[str, list[AcceptanceNote]] = {}
    may_have_note = {f.path for f in findings if f.check_id in _NOTED_ANYWHERE}
    quiet: set[str] = set()
    for file in files:
        examined = _checks_examine(file)
        if not examined and file.path not in may_have_note:
            continue
        notes, invalid = parse_notes(file)
        if examined:
            findings += invalid
        else:
            notes = [note for note in notes if note.check_id in _NOTED_ANYWHERE]
            quiet.add(file.path)
        notes_by_path[file.path] = notes

    by_path = {file.path: file for file in files}
    used: set[tuple[str, int]] = set()
    reviewed: list[ReviewedFinding] = []
    for finding in findings:
        note = (
            _matching_note(
                finding, by_path.get(finding.path), notes_by_path.get(finding.path, [])
            )
            if finding.can_accept
            else None
        )
        if note is not None:
            used.add((finding.path, note.line))
        reviewed.append(_reviewed(finding, note, block, accept_reviewed))
    for path, notes in notes_by_path.items():
        if path in quiet:
            continue
        for note in notes:
            if (path, note.line) not in used:
                stray = Finding(
                    "RIP-NOTE",
                    path,
                    note.line,
                    "added",
                    f"note for {note.check_id} matches no finding here",
                    informational=True,
                    can_accept=False,
                )
                reviewed.append(_reviewed(stray, None, block, accept_reviewed))
    valid = sum(len(notes) for path, notes in notes_by_path.items() if path not in quiet)
    return reviewed, valid + sum(1 for path, _ in used if path in quiet)


def _reviewed(
    finding: Finding, note: AcceptanceNote | None, block: bool, accept_reviewed: bool
) -> ReviewedFinding:
    accepted = note is not None
    self_accepted = accepted  # every note is on an added line in this sprint
    passed = accept_reviewed and (accepted or finding.accept_without_note)
    blocks = finding.always_blocks or (
        block and not finding.informational and not passed
    )
    return ReviewedFinding(
        finding, accepted, self_accepted, note.reason if note else None, blocks
    )


def _matching_note(
    finding: Finding, file: FileDiff | None, notes: list[AcceptanceNote]
) -> AcceptanceNote | None:
    if file is None or finding.line is None:
        return None
    notes = [n for n in notes if n.check_id == finding.check_id]
    if finding.side == "removed":
        hunk = _hunk_with_removed_line(file, finding.line)
        if hunk is None:
            return None
        lines = {ln.number for ln in hunk.lines if ln.side == "added"}
        return next((n for n in notes if n.line in lines), None)
    if finding.side in ("added", "current"):
        return next(
            (n for n in notes if n.line in (finding.line, finding.line - 1)), None
        )
    return None


def _hunk_with_removed_line(file: FileDiff, number: int) -> Hunk | None:
    for hunk in file.hunks:
        if any(ln.side == "removed" and ln.number == number for ln in hunk.lines):
            return hunk
    return None


def _checks_examine(file: FileDiff) -> bool:
    """Notes count only in files the checks look at, so documentation that
    quotes the syntax produces no findings. A generated file has no code
    checks, so only its secret checks (test and example files) can see a note."""

    kind = classify_path(file.path)
    if kind.is_excluded:
        return False
    if kind.is_test or kind.is_example:
        return True
    return _code_checks_examine(file)


def _code_checks_examine(file: FileDiff) -> bool:
    return _is_checked_code(file.path) and not file.is_binary and not file.is_submodule


def _is_checked_code(path: str) -> bool:
    kind = classify_path(path)
    return kind.is_code and not kind.is_excluded and not is_generated_path(path)


def _changes_non_test_code(files: list[FileDiff]) -> bool:
    for file in files:
        kind = classify_path(file.path)
        if kind.is_test or not _code_checks_examine(file):
            continue
        if any(
            ln.side == "removed" or (ln.side == "added" and not is_long_line(ln.text))
            for h in file.hunks
            for ln in h.lines
        ):
            return True
    return False


class _Counts(NamedTuple):
    checked: int
    not_checked: dict[str, int]
    not_read: dict[str, int]
    generated: tuple[str, ...]
    changed_lines: int
    long_lines: tuple[tuple[str, int], ...]
    keys_only_tests: int
    import_rules_and_keys: tuple[str, ...]
    import_rules_only: tuple[str, ...]


def _count(
    files: list[FileDiff], staged: list[StagedPath], judged: Collection[str]
) -> _Counts:
    # Files that only the import rules look at, or they and the key check.
    unexamined = {path for path in judged if not _is_checked_code(path)}
    excluded = {path for path in unexamined if classify_path(path).is_excluded}
    keys_too = unexamined - excluded
    checked, not_checked, not_read, generated, tests = _file_counts(
        files,
        [
            item
            for item in staged
            if item.path not in unexamined
            or (item.path in keys_too and is_generated_path(item.path))
        ],
    )
    long_lines = tuple(
        (file.path, number)
        for file in files
        if _code_checks_examine(file)
        for number in long_added_lines(file)
    )
    keys_only = keys_too | {path for path, _ in long_lines}
    tests |= {path for path in keys_only if classify_path(path).is_test}
    return _Counts(
        checked,
        not_checked,
        not_read,
        generated,
        changed_lines=sum(
            1
            for file in files
            for hunk in file.hunks
            for line in hunk.lines
            if line.side != "context"
        ),
        long_lines=long_lines,
        keys_only_tests=len(tests),
        import_rules_and_keys=tuple(
            sorted(
                keys_too | {f"{path}:{line}" for path, line in long_lines if path in judged}
            )
        ),
        import_rules_only=tuple(sorted(excluded)),
    )


def _file_counts(
    files: list[FileDiff], staged: list[StagedPath]
) -> tuple[int, dict[str, int], dict[str, int], tuple[str, ...], set[str]]:
    """Checked files, not-checked files by extension, those of them that no
    check reads at all, generated paths, and the test files among the files
    checked for keys only.

    Generated (minified or build-output) code files are listed by path, not
    counted by extension, so a skipped file can always be seen by name."""

    skipped = {f.path for f in files if f.is_binary or f.is_submodule}
    binary = {f.path for f in files if f.is_binary}
    checked = 0
    not_checked: dict[str, int] = {}
    not_read: dict[str, int] = {}
    generated: list[str] = []
    tests: set[str] = set()
    for item in staged:
        if is_secret_like_name(PurePosixPath(item.path).name):
            continue
        kind = classify_path(item.path)
        # A file with no text to read (binary), and RIP's own check rules, are
        # counted as not checked below, whatever kind of file they are.
        if item.path not in skipped and not kind.is_excluded:
            if kind.is_example:
                checked += 1
                continue
            if (kind.is_code or item.path.lower().endswith(".min.css")) and (
                is_generated_path(item.path)
            ):
                generated.append(item.path)
                if kind.is_test:
                    tests.add(item.path)
                continue
            if kind.is_code:
                checked += 1
                continue
        key = PurePosixPath(item.path).suffix.lower()
        if not key:
            key = "(binary)" if item.path in binary else "(no extension)"
        not_checked[key] = not_checked.get(key, 0) + 1
        if item.path in skipped or kind.is_excluded:
            not_read[key] = not_read.get(key, 0) + 1
        elif kind.is_test:
            tests.add(item.path)
    return (
        checked,
        dict(sorted(not_checked.items())),
        dict(sorted(not_read.items())),
        tuple(sorted(generated)),
        tests,
    )


def _example_values(
    root: Path, staged: list[StagedPath], sources: Sources
) -> dict[str, str]:
    """Values from every example file in the index, not only the changed ones,
    so an example committed earlier still catches a test added now."""

    values: dict[str, str] = {}
    for path in sorted(indexed_paths(sources.listing())):
        if not is_example_name(PurePosixPath(path).name):
            continue
        try:
            text = read_staged_file(root, path, staged)
        except GitError:
            continue
        for line in text.splitlines():
            for value in secret_values(line):
                values.setdefault(value, path)
    return values

