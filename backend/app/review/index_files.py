"""Read many tracked files, as staged or as committed, with one git call.

Names come first. Git lists the paths of one version with the id of each
blob; secret-like names, staged files that came from one, links and
submodules are dropped from that list, and content is then requested by blob id. A refused path therefore never
reaches git, and no path is ever parsed as git revision syntax.
"""

import os
from collections.abc import Iterable, Mapping
from pathlib import Path, PurePosixPath
from typing import Literal

from app.review.diff import parse_diff
from app.review.git import (
    DIFF_OPTIONS,
    GitError,
    has_head,
    list_staged,
    literal_pathspecs,
    paths_of_secret_changes,
    refusal,
    run_git,
    run_git_bytes,
)

Version = Literal["index", "HEAD"]

MAX_SOURCE_BYTES = 1_000_000
"""Larger files are left out: hardly any are written by hand."""

_BINARY_PROBE_BYTES = 8_000

_WORKING_COPY_DIFF = (
    "-c",
    # Refreshing compares files nobody asked about, and could run their filters.
    "diff.autoRefreshIndex=false",
    "diff",
    "-U0",
    "--no-renames",
)


def tracked_paths(repo: Path, version: Version) -> list[str]:
    """The regular files of one version that RIP may read.

    Secret-like names, staged files renamed or copied from one, links, submodules and files with an unresolved merge
    conflict are left out. ``HEAD`` has no files before the first commit.
    """

    return list(tracked_blobs(repo, version))


def read_many(repo: Path, paths: Iterable[str], version: Version) -> dict[str, str]:
    """The text of each of ``paths`` in one version.

    A path that ``tracked_paths`` would not list is left out, and so is a file
    that is binary or larger than ``MAX_SOURCE_BYTES``. Bytes that are not UTF-8
    become replacement characters.
    """

    return read_blobs(repo, _tracked(repo, paths, version))


def read_blobs(repo: Path, wanted: Mapping[str, str]) -> dict[str, str]:
    """As ``read_many``, for paths and blob ids taken from ``tracked_blobs``.

    To read several times from one version, list it once and use this: listing
    takes as many git calls as reading.
    """

    contents = _contents(repo, _small_blobs(repo, set(wanted.values())))

    return {
        path: contents[blob].decode("utf-8", errors="replace")
        for path, blob in wanted.items()
        if blob in contents and b"\0" not in contents[blob][:_BINARY_PROBE_BYTES]
    }


def unstaged_removed_lines(repo: Path, paths: list[str]) -> dict[str, set[int]]:
    """The staged line numbers that the working copy changed or removed.

    Files without such lines are left out. Git compares the index with the
    working copy itself, so RIP opens no working file. There is no answer for a
    file with a git filter (Git LFS, for example), because comparing it would run
    the filter's command, nor for one below a folder that is a link, because git
    would read outside the repository.
    """

    changed: dict[str, set[int]] = {}
    comparable = _without_filter(repo, _outside_links(repo, _tracked(repo, paths, "index")))

    # Only files in the index are named. Git reads a path as a folder too, so a
    # name that is now a folder would also ask for the secret files below it.
    for batch in literal_pathspecs(comparable):
        text = run_git(repo, [*_WORKING_COPY_DIFF, *DIFF_OPTIONS, "--", *batch])

        for file in parse_diff(text):
            lines = {
                line.number
                for hunk in file.hunks
                for line in hunk.lines
                if line.side == "removed"
            }
            if lines:
                changed.setdefault(file.path, set()).update(lines)

    return changed


def _outside_links(repo: Path, paths: Iterable[str]) -> list[str]:
    """The paths with no link or Windows junction among their folders."""

    linked = {PurePosixPath("."): False}

    def is_linked(folder: PurePosixPath) -> bool:
        if folder not in linked:
            here = repo / folder
            linked[folder] = (
                is_linked(folder.parent) or os.path.islink(here) or os.path.isjunction(here)
            )
        return linked[folder]

    return [path for path in paths if not is_linked(PurePosixPath(path).parent)]


def _without_filter(repo: Path, paths: list[str]) -> list[str]:
    """The paths that ``.gitattributes`` gives no filter. Asking runs none."""

    if not paths:
        return []

    names = "".join(f"{path}\0" for path in paths).encode("utf-8")
    answer = run_git_bytes(repo, ["check-attr", "-z", "--stdin", "filter"], names)
    # Three fields for each path, in the order asked: path, "filter", value.
    values = answer.split(b"\0")[2::3]

    if len(values) != len(paths):
        raise GitError("git listed the file attributes in an unexpected format")

    return [
        path
        for path, value in zip(paths, values, strict=True)
        if value in (b"unspecified", b"unset")
    ]


def _may_read(path: str) -> bool:
    return "\n" not in path and refusal(path) is None


def _tracked(repo: Path, paths: Iterable[str], version: Version) -> dict[str, str]:
    """The blob id of each of ``paths`` that is tracked and may be read."""

    allowed = [path for path in paths if _may_read(path)]

    if not allowed:
        return {}

    blobs = tracked_blobs(repo, version)

    return {path: blobs[path] for path in allowed if path in blobs}


def tracked_blobs(repo: Path, version: Version) -> dict[str, str]:
    """The blob id of each of the ``tracked_paths`` of one version."""

    if version == "index":
        listing = run_git(repo, ["ls-files", "-s", "-z"])
    elif has_head(repo):
        listing = run_git(repo, ["ls-tree", "-r", "-z", "HEAD"])
    else:
        return {}

    # Staged content can come from a secret file under another name.
    refused = paths_of_secret_changes(list_staged(repo)) if version == "index" else set()
    blobs: dict[str, str] = {}

    for entry in filter(None, listing.split("\0")):
        details, _, path = entry.partition("\t")
        fields = details.split(" ")

        if len(fields) != 3 or not path:
            raise GitError("git listed the tracked files in an unexpected format")

        if version == "index":
            mode, blob, stage = fields
            if stage != "0":  # one side of a merge conflict
                continue
        else:
            mode, _, blob = fields

        # 100644 and 100755 are files; 120000 is a link and 160000 a submodule.
        if mode.startswith("100") and path not in refused and _may_read(path):
            blobs[path] = blob

    return blobs


def _small_blobs(repo: Path, blobs: set[str]) -> list[str]:
    """The blobs that exist and are not too large, found without their content."""

    if not blobs:
        return []

    answer = run_git_bytes(repo, ["cat-file", "--batch-check", "--buffer"], _request(blobs))
    small: list[str] = []

    for line in answer.splitlines():
        size = _blob_size(line)

        if size is not None and size <= MAX_SOURCE_BYTES:
            small.append(line.split(b" ")[0].decode("ascii"))

    return small


def _contents(repo: Path, blobs: list[str]) -> dict[str, bytes]:
    """The content of each blob, from one git process.

    Each answer is a header line with the size, that many bytes, and a newline.
    The bytes are cut out by size, because they may contain anything.
    """

    if not blobs:
        return {}

    answer = run_git_bytes(repo, ["cat-file", "--batch", "--buffer"], _request(blobs))
    contents: dict[str, bytes] = {}
    position = 0

    for blob in blobs:
        header_end = answer.find(b"\n", position)
        header = answer[position : max(header_end, position)]

        if not header.startswith(blob.encode("ascii") + b" "):
            raise _unexpected_answer()

        size = _blob_size(header)
        position = header_end + 1

        if size is None:
            continue

        end = position + size

        if answer[end : end + 1] != b"\n":
            raise _unexpected_answer()

        contents[blob] = answer[position:end]
        position = end + 1

    return contents


def _request(blobs: Iterable[str]) -> bytes:
    return "".join(f"{blob}\n" for blob in blobs).encode("ascii")


def _blob_size(header: bytes) -> int | None:
    """The size in ``<id> blob <size>``, or None for ``<id> missing``."""

    fields = header.split(b" ")

    if len(fields) == 2 and fields[1] == b"missing":
        return None

    if len(fields) != 3 or fields[1] != b"blob" or not fields[2].isdigit():
        raise _unexpected_answer()

    return int(fields[2])


def _unexpected_answer() -> GitError:
    return GitError("git returned file contents in an unexpected format")
