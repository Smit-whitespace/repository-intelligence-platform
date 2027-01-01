"""Read many tracked files, as staged or as committed, with one git call.

Names come first. Git lists the paths of one version with the id of each
blob; secret-like names, staged files that came from one, links and submodules
are dropped from that list, and content is then requested by blob id. A refused
path therefore never reaches git, and no path is ever parsed as git revision syntax.
"""

import contextlib
import os
import subprocess
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Literal

from app.core.security.secret_files import is_secret_like_name
from app.review.diff import parse_diff
from app.review.git import (
    DIFF_OPTIONS,
    GitError,
    StagedPath,
    has_head,
    list_staged,
    literal_pathspecs,
    paths_of_secret_changes,
    refusal,
    run_git,
    run_git_bytes,
    start_git,
)

Version = Literal["index", "HEAD"]

MAX_SOURCE_BYTES = 1_000_000
"""Larger files are left out: hardly any are written by hand."""

_BINARY_PROBE_BYTES = 8_000

TOO_LARGE = "larger than 1 MB"
NOT_TEXT = "not text"
A_LINK = "a link"
NOT_IN_CLONE = "not in this clone"


@dataclass(frozen=True)
class Tracked:
    """Everything git tracks in one version. Only ``blobs`` may be read."""

    blobs: dict[str, str]
    """The blob id of each file that RIP may read."""
    refused: dict[str, str]
    """The other paths, each with the reason. Their content is never requested."""


@dataclass(frozen=True)
class Contents:
    texts: dict[str, str]
    left_out: dict[str, str]
    """The paths without a text, each with the reason."""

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

    Secret-like names, staged files renamed or copied from one, links, submodules
    and files with an unresolved merge conflict are left out. ``HEAD`` has no
    files before the first commit.
    """

    return list(list_tracked(repo, version).blobs)


def read_many(repo: Path, paths: Iterable[str], version: Version) -> dict[str, str]:
    """The text of each of ``paths`` in one version.

    A path that ``tracked_paths`` would not list is left out, and so is a file
    that is binary or larger than ``MAX_SOURCE_BYTES``. Bytes that are not UTF-8
    become replacement characters.
    """

    return read_blobs(repo, _tracked(repo, paths, version)).texts


def read_blobs(
    repo: Path, wanted: Mapping[str, str], reader: "BlobReader | None" = None
) -> Contents:
    """As ``read_many``, for paths and blob ids taken from ``Tracked.blobs``.

    To read several times from one version, list it once and use this: listing
    takes as many git calls as reading. With a ``reader`` it starts no git process
    of its own.
    """

    if reader is None:
        sizes = _sizes(repo, set(wanted.values()))
        contents = _contents(
            repo, [blob for blob, size in sizes.items() if size <= MAX_SOURCE_BYTES]
        )
    else:
        sizes, contents = reader.read(set(wanted.values()))

    found = Contents({}, {})

    for path, blob in wanted.items():
        if blob not in contents:
            found.left_out[path] = TOO_LARGE if blob in sizes else NOT_IN_CLONE
        elif is_text(contents[blob]):
            found.texts[path] = contents[blob].decode("utf-8", errors="replace")
        else:
            found.left_out[path] = NOT_TEXT

    return found


class BlobReader:
    """One git process that is asked for blobs until ``close``.

    Starting git takes longer than all it does here, and the hook reads files in
    several rounds. Blobs are asked for one by one, so that neither side can block
    the other. Git says the size first: of a blob that is too large, nothing is
    read, and the process is ended.
    """

    def __init__(self, repo: Path) -> None:
        self._repo = repo
        self._process: subprocess.Popen[bytes] | None = None

    def __enter__(self) -> "BlobReader":
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def read(self, blobs: Iterable[str]) -> tuple[dict[str, int], dict[str, bytes]]:
        """The size of each blob that git has, and the content of those not too large."""

        sizes: dict[str, int] = {}
        contents: dict[str, bytes] = {}

        try:
            for blob in blobs:
                size, content = self._ask(blob)

                if size is not None:
                    sizes[blob] = size

                if content is not None:
                    contents[blob] = content
        except (OSError, ValueError):
            self.close()
            raise GitError("git stopped while it was read from") from None
        except GitError:
            self.close()
            raise

        return sizes, contents

    def _ask(self, blob: str) -> tuple[int | None, bytes | None]:
        if self._process is None:
            self._process = start_git(self._repo, ["cat-file", "--batch"])

        requests, answers = self._process.stdin, self._process.stdout
        assert requests is not None and answers is not None

        requests.write(_request([blob]))
        requests.flush()
        header = answers.readline().removesuffix(b"\n")

        if not header.startswith(blob.encode("ascii") + b" "):
            raise _unexpected_answer()

        size = _blob_size(header)

        if size is None:
            return None, None

        if size > MAX_SOURCE_BYTES:
            self.close()
            return size, None

        content = answers.read(size)

        if len(content) != size or answers.read(1) != b"\n":
            raise _unexpected_answer()

        return size, content

    def close(self) -> None:
        process, self._process = self._process, None

        if process is None:
            return

        process.kill()

        for stream in (process.stdin, process.stdout):
            if stream is not None:
                with contextlib.suppress(OSError):
                    stream.close()

        process.wait()


def is_text(content: bytes) -> bool:
    return b"\0" not in content[:_BINARY_PROBE_BYTES]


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

    names = "".join(f"{path}\0" for path in paths).encode("utf-8", "surrogateescape")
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

    blobs = list_tracked(repo, version).blobs

    return {path: blobs[path] for path in allowed if path in blobs}


def list_index(repo: Path) -> str:
    """What git says about every file in the index. ``indexed_paths`` reads it."""

    return run_git(repo, ["ls-files", "-s", "-z"])


def indexed_paths(listing: str) -> set[str]:
    """Every path of an index listing, secret-like ones too: they are only named."""

    return {entry.partition("\t")[2] for entry in listing.split("\0")} - {""}


def list_tracked(
    repo: Path,
    version: Version,
    staged: list[StagedPath] | None = None,
    listing: str | None = None,
) -> Tracked:
    """Every path of one version. Only names are listed: no content is read.

    ``staged`` is what ``list_staged`` returned, and ``listing`` what
    ``list_index`` returned, if that was asked already.
    """

    from_secret: set[str] = set()

    if version == "index":
        listing = list_index(repo) if listing is None else listing
        # Staged content can come from a secret file under another name.
        from_secret = paths_of_secret_changes(list_staged(repo) if staged is None else staged)
    else:
        try:
            listing = run_git(repo, ["ls-tree", "-r", "-z", "HEAD"])
        except GitError:
            if has_head(repo):
                raise
            return Tracked({}, {})

    tracked = Tracked({}, {})

    for entry in filter(None, listing.split("\0")):
        details, _, path = entry.partition("\t")
        fields = details.split(" ")

        if len(fields) != 3 or not path:
            raise GitError("git listed the tracked files in an unexpected format")

        if version == "index":
            mode, blob, stage = fields
        else:
            mode, _, blob = fields
            stage = "0"

        reason = _why_refused(path, mode, stage, from_secret)

        if reason is None:
            tracked.blobs[path] = blob
        else:
            tracked.refused[path] = reason

    return tracked


def _why_refused(path: str, mode: str, stage: str, from_secret: set[str]) -> str | None:
    """Why a tracked path is not read, or None if it may be."""

    if not _may_read(path):
        if is_secret_like_name(PurePosixPath(path).name.rstrip(" .")):
            return "a secret-like name, which RIP never reads"
        return "a name that RIP does not pass to git"
    if path in from_secret:
        return "part of a change to a secret file"
    if stage != "0":  # one side of a merge conflict
        return "an unresolved merge conflict"
    if mode == "120000":
        return A_LINK
    # 100644 and 100755 are files; 160000 is a submodule.
    return None if mode.startswith("100") else "a submodule"


def _sizes(repo: Path, blobs: set[str]) -> dict[str, int]:
    """The size of each blob that git has, found without its content."""

    if not blobs:
        return {}

    answer = run_git_bytes(repo, ["cat-file", "--batch-check", "--buffer"], _request(blobs))
    sizes: dict[str, int] = {}

    for line in answer.splitlines():
        size = _blob_size(line)

        if size is not None:
            sizes[line.split(b" ")[0].decode("ascii")] = size

    return sizes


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
