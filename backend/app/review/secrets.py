"""Secret checks: S1 (tests), S2 (example files), S3 (secret files)."""

from collections.abc import Iterator
from pathlib import PurePosixPath

from app.core.security.secret_files import is_secret_like_name
from app.review.diff import DiffLine, FileDiff
from app.review.git import StagedPath
from app.review.models import Finding
from app.review.paths import classify_path
from app.review.values import (
    assignment_in,
    credential_tokens,
    has_credential_shape,
    is_placeholder,
    is_secret_like_key,
    literals_in,
    mask_value,
)


def _added_lines(file: FileDiff) -> Iterator[DiffLine]:
    if file.is_binary or file.is_submodule or file.is_deleted:
        return
    for hunk in file.hunks:
        for line in hunk.lines:
            if line.side == "added":
                yield line


def is_secret_staged(item: StagedPath) -> bool:
    """True when the path, or the path a rename or copy came from, is secret-like."""

    return is_secret_like_name(PurePosixPath(item.path).name) or (
        item.old_path is not None
        and is_secret_like_name(PurePosixPath(item.old_path).name)
    )


def check_secret_files(staged: list[StagedPath]) -> list[Finding]:
    """S3. A deleted secret file has no content to leak, so it is not flagged.

    A rename or copy away from a secret file counts: its old content would
    otherwise appear in the diff.
    """

    findings: list[Finding] = []
    for item in staged:
        if item.status.startswith("D") or not is_secret_staged(item):
            continue
        if is_secret_like_name(PurePosixPath(item.path).name):
            message = "secret file is staged; its content was not read"
        else:
            message = (
                f"secret file {item.old_path} is renamed or copied to {item.path}; "
                "its content was not read"
            )
        findings.append(
            Finding(
                check_id="RIP-S3",
                path=item.path,
                line=None,
                side="file",
                message=message,
                can_accept=False,
                always_blocks=True,
            )
        )
    return findings


def check_example_values(files: list[FileDiff]) -> list[Finding]:
    """S2: a real-looking value in an example file, even commented out."""

    findings: list[Finding] = []
    for file in files:
        kind = classify_path(file.path)
        if not kind.is_example or kind.is_excluded:
            continue
        for line in _added_lines(file):
            message = _example_message(line.text)
            if message is not None:
                findings.append(
                    Finding("RIP-S2", file.path, line.number, "added", message),
                )
    return findings


def _example_message(text: str) -> str | None:
    assignment = assignment_in(text)
    if (
        assignment is not None
        and is_secret_like_key(assignment[0])
        and not is_placeholder(assignment[1])
    ):
        name, value = assignment
        return f"example file gives {name} a real-looking value {mask_value(value)}"
    for literal in credential_tokens(text):
        if has_credential_shape(literal):
            return f"example file holds a credential-shaped value {mask_value(literal)}"
    return None


def check_test_secrets(
    files: list[FileDiff],
    example_values: dict[str, str],
) -> list[Finding]:
    """S1. ``example_values`` maps each non-placeholder example-file value to
    the example file it came from."""

    findings: list[Finding] = []
    for file in files:
        kind = classify_path(file.path)
        if not kind.is_test or kind.is_excluded:
            continue
        for line in _added_lines(file):
            message = _test_message(line.text, example_values)
            if message is not None:
                findings.append(
                    Finding("RIP-S1", file.path, line.number, "added", message),
                )
    return findings


def _test_message(text: str, example_values: dict[str, str]) -> str | None:
    for literal in literals_in(text):
        if has_credential_shape(literal):
            return f"test holds a credential-shaped value {mask_value(literal)}"
        source = example_values.get(literal)
        if source is not None:
            return (
                f"test holds the value {mask_value(literal)} "
                f"from example file {source}"
            )
    return None
