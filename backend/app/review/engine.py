"""The review engine: gather the staged changes, run every check, apply notes.

``review_parsed`` is pure (no git) so measurements can reuse it;
``review_staged`` gathers its inputs from git.
"""

import time
from pathlib import Path, PurePosixPath

from app.core.security.secret_files import is_example_name, is_secret_like_name
from app.review.acceptance import AcceptanceNote, parse_notes
from app.review.diff import FileDiff, Hunk, parse_diff
from app.review.git import (
    GitError,
    StagedPath,
    list_staged,
    read_staged_file,
    repo_root,
    run_git,
    staged_diff,
)
from app.review.models import Finding
from app.review.paths import (
    classify_path,
    is_generated_path,
    is_long_line,
    long_added_lines,
)
from app.review.report import ReviewedFinding, ReviewReport
from app.review.secrets import (
    check_example_values,
    check_secret_files,
    check_test_secrets,
    is_secret_staged,
)
from app.review.values import (
    assignment_in,
    credential_tokens,
    has_credential_shape,
    is_placeholder,
    is_secret_like_key,
)
from app.review.weakening import check_weakening


def review_staged(repo: Path, *, block: bool, accept_reviewed: bool) -> ReviewReport:
    started = time.perf_counter()
    root = repo_root(repo)
    staged = list_staged(root)
    exclude: list[str] = []
    for item in staged:
        if is_secret_staged(item):
            exclude.append(item.path)
            if item.old_path is not None:
                exclude.append(item.old_path)
    files = parse_diff(staged_diff(root, exclude))
    example_values = _example_values(root)
    return review_parsed(
        files,
        staged,
        example_values,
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
    findings: list[Finding] = check_secret_files(staged)
    findings += check_example_values(files)
    findings += check_test_secrets(files, example_values)
    findings += check_weakening(
        files, commit_changes_non_test_code=_changes_non_test_code(files)
    )

    notes_by_path: dict[str, list[AcceptanceNote]] = {}
    valid_notes = 0
    for file in files:
        if not _checks_examine(file):
            continue
        notes, invalid = parse_notes(file)
        notes_by_path[file.path] = notes
        valid_notes += len(notes)
        findings += invalid

    by_path = {file.path: file for file in files}
    used: set[tuple[str, int]] = set()
    reviewed_list: list[ReviewedFinding] = []
    for finding in findings:
        item = _review_finding(
            finding,
            by_path.get(finding.path),
            notes_by_path.get(finding.path, []),
            used,
            block=block,
            accept_reviewed=accept_reviewed,
        )
        reviewed_list.append(item)
    for path, notes in notes_by_path.items():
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
                reviewed_list.append(
                    _review_finding(
                        stray, None, [], used, block=block, accept_reviewed=accept_reviewed
                    )
                )
    reviewed = tuple(reviewed_list)
    checked, not_checked, generated = _file_counts(files, staged)
    return ReviewReport(
        findings=reviewed,
        checked_files=checked,
        changed_lines=sum(
            1
            for file in files
            for hunk in file.hunks
            for line in hunk.lines
            if line.side != "context"
        ),
        not_checked=not_checked,
        generated=generated,
        long_lines=tuple(
            (file.path, number)
            for file in files
            if _code_checks_examine(file)
            for number in long_added_lines(file)
        ),
        notes=valid_notes,
        seconds=seconds,
        blocking_requested=block,
    )


def _review_finding(
    finding: Finding,
    file: FileDiff | None,
    notes: list[AcceptanceNote],
    used: set[tuple[str, int]],
    *,
    block: bool,
    accept_reviewed: bool,
) -> ReviewedFinding:
    note = _matching_note(finding, file, notes) if finding.can_accept else None
    if note is not None:
        used.add((finding.path, note.line))
    accepted = note is not None
    self_accepted = accepted  # every note is on an added line in this sprint
    blocks = finding.always_blocks or (
        block
        and not finding.informational
        and (not accepted or (self_accepted and not accept_reviewed))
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
    if finding.side == "added":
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
    kind = classify_path(file.path)
    return (
        kind.is_code
        and not kind.is_excluded
        and not file.is_binary
        and not file.is_submodule
        and not is_generated_path(file.path)
    )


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


def _file_counts(
    files: list[FileDiff], staged: list[StagedPath]
) -> tuple[int, dict[str, int], tuple[str, ...]]:
    """Checked files, not-checked files by extension, and generated paths.

    Generated (minified or build-output) code files are listed by path, not
    counted by extension, so a skipped file can always be seen by name."""

    skipped = {f.path for f in files if f.is_binary or f.is_submodule}
    binary = {f.path for f in files if f.is_binary}
    checked = 0
    not_checked: dict[str, int] = {}
    generated: list[str] = []
    for item in staged:
        if is_secret_like_name(PurePosixPath(item.path).name):
            continue
        kind = classify_path(item.path)
        if kind.is_example:
            if not kind.is_excluded and item.path not in skipped:
                checked += 1
            continue
        if (kind.is_code or item.path.lower().endswith(".min.css")) and (
            is_generated_path(item.path)
        ):
            if not kind.is_excluded:
                generated.append(item.path)
            continue
        if kind.is_code:
            if not kind.is_excluded and item.path not in skipped:
                checked += 1
            continue
        key = PurePosixPath(item.path).suffix.lower()
        if not key:
            key = "(binary)" if item.path in binary else "(no extension)"
        not_checked[key] = not_checked.get(key, 0) + 1
    return checked, dict(sorted(not_checked.items())), tuple(sorted(generated))


def _example_values(root: Path) -> dict[str, str]:
    """Values from every example file in the index, not only the changed ones,
    so an example committed earlier still catches a test added now."""

    values: dict[str, str] = {}
    for path in run_git(root, ["ls-files", "-z"]).split("\0"):
        if not path or not is_example_name(PurePosixPath(path).name):
            continue
        try:
            text = read_staged_file(root, path)
        except GitError:
            continue
        for line in text.splitlines():
            for value in _secret_values(line):
                values.setdefault(value, path)
    return values


def _secret_values(line: str) -> list[str]:
    found = [t for t in credential_tokens(line) if has_credential_shape(t)]
    assignment = assignment_in(line)
    if assignment is not None:
        name, value = assignment
        if is_secret_like_key(name) and not is_placeholder(value):
            found.append(value)
    return found
