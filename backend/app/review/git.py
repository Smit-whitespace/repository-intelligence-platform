"""Read staged changes from git without ever touching secret files.

Every git call goes through ``run_git_bytes``: an argument list (never a
shell), no optional locks, and options that stop repository settings
from running commands or changing the output format. The inherited
environment is kept on purpose: ``GIT_INDEX_FILE`` is how
``git commit <path>`` points git at its temporary index.

Content is requested in two steps. First the staged paths are listed by
name only. Then the diff is requested with a pathspec that leaves out
every secret-like path, so a secret file's content never reaches RIP.
"""

import logging
import os
import re
import subprocess
from collections.abc import Collection, Iterable
from dataclasses import dataclass, replace
from functools import cache
from pathlib import Path, PurePosixPath

from app.core.security.programs import find_program, folders_on_path
from app.core.security.secret_files import is_secret_like_name

logger = logging.getLogger(__name__)

_SAFE_OPTIONS = (
    "-c",
    "core.fsmonitor=false",
    "-c",
    "core.quotepath=off",
)

DIFF_OPTIONS = (
    "--no-ext-diff",
    "--no-textconv",
    "--no-color",
    "--src-prefix=a/",
    "--dst-prefix=b/",
    # Otherwise ``diff.submodule=diff`` shows the files of a submodule, its .env too.
    "--submodule=short",
)

_FIND_RENAMES = ("-M", "-C", "-l1000")
"""The limit is git's own, said here because a lower ``diff.renameLimit`` would
hide that a file was renamed from a secret one. With more new and old files than
this, git compares none that were also edited: a thousand of each took 6 seconds."""

_UNCHANGED_RENAMES = ("-M100%", "-C100%")
"""Only files with the very same content, which git finds without reading any."""

MAX_PATHSPEC_CHARACTERS = 20_000
"""The most characters of paths on one git command line. Windows allows
32,767 for the whole command."""

_WINDOWS_COMMAND_TOO_LONG = 206


class GitError(Exception):
    """Raised when git is missing or a git command fails.

    The message is written for the person running the command.
    """


class OutputTooLong(GitError):
    """Raised when git was ended because it gave more than was asked for."""


@dataclass(frozen=True)
class StagedPath:
    """One path in the index that differs from ``HEAD``."""

    path: str
    """The path as staged (the new path for a rename or copy)."""

    status: str
    """Git's status: ``A``, ``M``, ``D``, ``R100``, ``C75``, ..."""

    old_path: str | None
    """Where a renamed or copied path came from, otherwise ``None``."""

    in_clone: bool = True
    """False if a partial clone lacks the content, old or new. ``mark_missing``
    finds this out, and only after git failed."""

    @property
    def paths(self) -> tuple[str, ...]:
        """Every path the change touches."""

        return (self.path,) if self.old_path is None else (self.path, self.old_path)


def is_secret_staged(item: StagedPath) -> bool:
    """True when the path, or the path a rename or copy came from, is secret-like."""

    return any(is_secret_like_name(PurePosixPath(path).name) for path in item.paths)


def paths_of_secret_changes(staged: Iterable[StagedPath]) -> set[str]:
    """Every path of the staged changes that involve a secret-like name.

    A file renamed or copied from ``.env`` still holds what ``.env`` held.
    """

    return {path for item in staged if is_secret_staged(item) for path in item.paths}


REPOSITORY_VARIABLES = (
    "GIT_DIR",
    "GIT_WORK_TREE",
    "GIT_INDEX_FILE",
    "GIT_COMMON_DIR",
    "GIT_OBJECT_DIRECTORY",
    "GIT_ALTERNATE_OBJECT_DIRECTORIES",
    "GIT_NAMESPACE",
    "GIT_PREFIX",
)


def forget_repository_variables() -> None:
    """Remove the variables that tell git which repository to use from this process.

    ``run_git_bytes`` passes the environment on, because ``git commit -a`` hands a hook
    its temporary index through ``GIT_INDEX_FILE``; the command and the hook keep
    them. A long-running process (the MCP server, the API) is tied to one folder
    and may be started from a hook or an editor's git shell: with ``GIT_DIR`` set
    it would read another repository's staged files. It calls this at startup.
    """

    for name in REPOSITORY_VARIABLES:
        os.environ.pop(name, None)


def run_git(
    repo: Path,
    args: list[str],
) -> str:
    """Run one git command in ``repo`` and return its standard output as text.

    Raises ``GitError`` when git is not installed or exits non-zero.
    """

    return _decode(run_git_bytes(repo, args))


def run_git_bytes(
    repo: Path,
    args: list[str],
    stdin: bytes | None = None,
) -> bytes:
    """Run one git command in ``repo`` and return its standard output unchanged.

    ``stdin`` is sent while the output is read, so neither side can block the
    other however long both are. Raises ``GitError`` when git is not installed
    or exits non-zero.
    """

    completed = _run(repo, args, stdin)

    if completed.returncode != 0:
        raise _failed(args, completed.stderr)

    return completed.stdout


def _run(
    repo: Path,
    args: list[str],
    stdin: bytes | None = None,
) -> "subprocess.CompletedProcess[bytes]":
    try:
        return subprocess.run(
            [_git_program(), *_SAFE_OPTIONS, *args],
            cwd=repo,
            env=_environment(),
            input=stdin,
            capture_output=True,
            check=False,
        )
    except OSError as error:
        raise _not_started(repo, error) from None


def _failed(args: list[str], message: bytes) -> GitError:
    detail = message.decode("utf-8", errors="replace").strip()
    logger.debug("git %s failed: %s", args, detail)

    return GitError(detail or f"git {args[0]} failed")


def start_git(
    repo: Path,
    args: list[str],
) -> "subprocess.Popen[bytes]":
    """Start a git command that answers while it is being asked.

    Its messages are dropped. The caller ends it.
    """

    try:
        return subprocess.Popen(
            [_git_program(), *_SAFE_OPTIONS, *args],
            cwd=repo,
            env=_environment(),
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
        )
    except OSError as error:
        raise _not_started(repo, error) from None


def _run_bounded(
    repo: Path,
    args: list[str],
    at_most: int,
) -> bytes:
    """As ``run_git_bytes``, but git is ended when its output gets too long."""

    with start_git(repo, args) as process:
        assert process.stdin is not None and process.stdout is not None
        process.stdin.close()
        output = process.stdout.read(at_most + 1)

        if len(output) > at_most:
            process.kill()
            raise OutputTooLong(f"git {args[0]} gave more than {at_most} bytes")

    if process.returncode != 0:
        raise GitError(f"git {args[0]} failed")

    return output


def _git_program() -> str:
    """The full path of git. Started by its bare name, Windows would run a
    ``git.exe`` in the repository that the hook stands in."""

    return _git_on(os.environ.get("PATH"))


@cache
def _git_on(path: str | None) -> str:
    """Looked for once for each value of ``PATH``; a failure is not kept.

    On Windows only ``git.exe`` counts, as before. A ``git.cmd`` would go through
    ``cmd.exe``, which reads some characters of a path as commands.
    """

    found = find_program("git.exe" if os.name == "nt" else "git")

    if found is None:
        raise FileNotFoundError("git")

    return found


_PATH_SETTINGS = {
    "GIT_LITERAL_PATHSPECS",
    "GIT_GLOB_PATHSPECS",
    "GIT_NOGLOB_PATHSPECS",
    "GIT_ICASE_PATHSPECS",
}


def _environment() -> dict[str, str]:
    """The user's own, without what changes the meaning of the paths RIP names.

    Git starts programs too, so it gets the same rules for finding them as RIP
    has. And it may not download what a partial clone lacks: one file at a time,
    that would hold up the commit, or ask for a password. Git 2.45 and later obey.
    """

    kept = {
        name: value for name, value in os.environ.items() if name.upper() not in _PATH_SETTINGS
    }

    if "PATH" in kept:
        kept["PATH"] = os.pathsep.join(folders_on_path())

    return {
        **kept,
        "GIT_OPTIONAL_LOCKS": "0",
        "GIT_NO_LAZY_FETCH": "1",
        # In capitals, as Python has the names on Windows: one may be there already.
        "NODEFAULTCURRENTDIRECTORYINEXEPATH": "1",
    }


def _not_started(
    repo: Path,
    error: OSError,
) -> GitError:
    if isinstance(error, FileNotFoundError):
        # Windows reports a command line that is too long as a missing file.
        if getattr(error, "winerror", None) == _WINDOWS_COMMAND_TOO_LONG:
            return GitError("the git command was too long")

        if not repo.is_dir():
            return GitError(f"{repo} is not a directory")

        return GitError("git was not found on PATH")

    # PermissionError, a too-long command line outside Windows, ...: name it,
    # never crash.
    return GitError(
        f"git could not be started ({type(error).__name__}: {error.strerror or 'unknown'})"
    )


def has_head(
    repo: Path,
) -> bool:
    """False only when ``HEAD`` names a branch that does not exist yet.

    Raises ``GitError`` when ``repo`` is not a repository, or when its branch is
    damaged: "no commit yet" would make every file look new.
    """

    try:
        run_git(repo, ["rev-parse", "--verify", "--quiet", "HEAD"])
    except GitError:
        # Fails when HEAD names no branch, or this is not a repository.
        branch = run_git(repo, ["symbolic-ref", "--quiet", "HEAD"]).strip()
        located = run_git(repo, ["rev-parse", "--git-path", branch]).strip()

        if (repo / located).is_file():
            raise GitError(f"git cannot read the current branch ({branch})") from None

        return False

    return True


def repo_root(
    start: Path,
) -> Path:
    """Return the top-level directory of the repository containing ``start``."""

    return Path(run_git(start, ["rev-parse", "--show-toplevel"]).strip())


def list_staged(
    repo: Path,
) -> list[StagedPath]:
    """List staged paths by name and status, without any content.

    Git reads files to find renames. If a partial clone lacks one, git fails; the
    other files are then compared without it, so a rename from a secret file among
    them is still found.
    """

    try:
        return _listed(repo, _FIND_RENAMES)
    except GitError:
        staged = mark_missing(repo, _listed(repo, _UNCHANGED_RENAMES))

    missing = [item for item in staged if not item.in_clone]
    excluded = [_exclude(path) for item in missing for path in item.paths]

    if not missing or _length(excluded) > MAX_PATHSPEC_CHARACTERS:
        return staged

    return [*_listed(repo, _FIND_RENAMES, excluded), *missing]


def _listed(
    repo: Path,
    renames: Iterable[str],
    pathspecs: Iterable[str] = (),
) -> list[StagedPath]:
    output = run_git(
        repo, ["diff", "--cached", "--name-status", "-z", *renames, "--", *pathspecs]
    )
    fields = output.split("\0")
    entries: list[StagedPath] = []
    index = 0

    while index < len(fields) and fields[index]:
        status = fields[index]
        width = 3 if status[0] in "RC" else 2
        if index + width > len(fields) or not all(fields[index + 1 : index + width]):
            raise GitError("git listed the staged changes in an unexpected format")
        if width == 3:
            entries.append(StagedPath(fields[index + 2], status, fields[index + 1]))
        else:
            entries.append(StagedPath(fields[index + 1], status, None))
        index += width

    return entries


def mark_missing(
    repo: Path,
    staged: list[StagedPath],
) -> list[StagedPath]:
    """``staged``, with the changes marked that a partial clone lacks content of."""

    listing = run_git(
        repo, ["diff", "--cached", "--raw", "--no-abbrev", "--no-renames", "-z"]
    )
    blobs: dict[str, set[str]] = {}
    fields = listing.split("\0")

    for details, path in zip(fields[::2], fields[1::2], strict=False):
        old_mode, new_mode, old, new, _ = details.removeprefix(":").split(" ")

        for mode, blob in ((old_mode, old), (new_mode, new)):
            # 000000 stands for no file, and 160000 for a submodule.
            if mode not in ("000000", "160000"):
                blobs.setdefault(blob, set()).add(path)

    asked = "".join(f"{blob}\n" for blob in blobs).encode("ascii")
    answer = run_git_bytes(repo, ["cat-file", "--batch-check"], asked).decode("ascii")
    missing = {
        path
        for line in answer.splitlines()
        if line.endswith(" missing")
        for path in blobs[line.split(" ")[0]]
    }

    return [replace(item, in_clone=missing.isdisjoint(item.paths)) for item in staged]


def staged_change(
    repo: Path,
    staged: list[StagedPath],
    context: int = 3,
    *,
    leave_out: Collection[StagedPath] = (),
    at_most: int | None = None,
) -> tuple[str, list[StagedPath]]:
    """``staged_diff``, also in a clone that lacks some of the files.

    The changes to those are left out, and marked in the list that is returned.
    """

    try:
        text = staged_diff(repo, staged, context, leave_out=leave_out, at_most=at_most)
    except OutputTooLong:
        raise
    except GitError:
        marked = mark_missing(repo, staged)

        if marked == staged:
            raise

        staged = marked
        text = staged_diff(repo, staged, context, leave_out=leave_out, at_most=at_most)

    return text, staged


def staged_diff(
    repo: Path,
    staged: list[StagedPath],
    context: int = 3,
    *,
    leave_out: Collection[StagedPath] = (),
    at_most: int | None = None,
) -> str:
    """Return the diff of ``staged``, which is what ``list_staged`` returned.

    Every secret-like path is left out, with the path a rename or copy came
    from, so its content is never requested from git; ``leave_out`` names more
    changes to treat the same way, and so is one whose content is not in this
    clone. ``context`` is the number of unchanged lines kept around each change.
    More than ``at_most`` bytes are an ``OutputTooLong`` error.
    """

    left_out = {
        path
        for item in staged
        if is_secret_staged(item) or not item.in_clone or item in leave_out
        for path in item.paths
    }
    args = ["diff", "--cached", f"-U{int(context)}", *_FIND_RENAMES, *DIFF_OPTIONS]
    excluded = [_exclude(path) for path in sorted(left_out)]

    if not excluded:
        commands = [args]
    elif _length(excluded) <= MAX_PATHSPEC_CHARACTERS:
        commands = [[*args, "--", *excluded]]
    else:
        # Too many paths to leave out in one command: ask for the others by name.
        batches = _batches(_allowed_pathspecs(staged, left_out))
        commands = [[*args, "--", *batch] for batch in batches]

    if at_most is None:
        return "".join(run_git(repo, command) for command in commands)

    texts: list[bytes] = []

    for command in commands:
        texts.append(_run_bounded(repo, command, at_most - sum(map(len, texts))))

    return "".join(map(_decode, texts))


NOT_UTF8 = re.compile("[\udc80-\udcff]")
"""A byte of a path that is not UTF-8, as ``_decode`` keeps it."""


def _exclude(path: str) -> str:
    return _pathspec(path, "exclude,")


def _pathspec(path: str, magic: str = "") -> str:
    """The pathspec for one path.

    A Windows command line can't hold a byte that is not UTF-8. ``?`` stands for
    any one byte there, so a name that differs in that byte alone is meant too.
    """

    if not _is_inexact(path):
        return f":({magic}literal){path}"

    return f":({magic}glob)" + NOT_UTF8.sub("?", re.sub(r"[*?[]", r"[\g<0>]", path))


def _is_inexact(path: str) -> bool:
    return os.name == "nt" and NOT_UTF8.search(path) is not None


def _length(arguments: Iterable[str]) -> int:
    return sum(len(argument) + 1 for argument in arguments)


def _allowed_pathspecs(
    staged: list[StagedPath],
    left_out: set[str],
) -> list[list[str]]:
    """The pathspecs that ask for each change that is not left out.

    Changes joined by a rename or copy are one group: git only finds where a
    file came from if both paths are in the same command.
    """

    # git reads a path as a folder too, so ``conf`` would also ask for
    # ``conf/.env`` when a file was replaced by a folder or the other way round.
    below: dict[str, list[str]] = {}

    for path in sorted(left_out):
        for parent in PurePosixPath(path).parents:
            below.setdefault(str(parent), []).append(path)

    groups: dict[str, list[str]] = {}

    for item in staged:
        if item.path in left_out:
            continue

        joined: list[str] = []

        for path in item.paths:
            if path not in left_out:
                joined += [known for known in groups.get(path, [path]) if known not in joined]

        for path in joined:
            groups[path] = joined

    unique = {id(group): group for group in groups.values()}

    return [
        [
            *map(_pathspec, group),
            *(_exclude(path) for parent in group for path in below.get(parent, [])),
            # Whatever else the pathspec may mean, it must not be one of these.
            *(
                _exclude(path)
                for asked in filter(_is_inexact, group)
                for path in sorted(left_out)
                if len(_encode(path)) == len(_encode(asked))
            ),
        ]
        for group in unique.values()
    ]


def literal_pathspecs(paths: Iterable[str]) -> list[list[str]]:
    """Pathspecs that name exactly ``paths``, in batches that fit a command line.

    On Windows a path that is not UTF-8 can't be named, and is left out.
    """

    return _batches([[_pathspec(path)] for path in paths if not _is_inexact(path)])


def _batches(groups: list[list[str]]) -> list[list[str]]:
    """Join groups into batches of at most ``MAX_PATHSPEC_CHARACTERS``. A group
    is never split, so one that is longer than that is a batch of its own."""

    batches: list[list[str]] = []
    length = 0

    for group in groups:
        added = _length(group)

        if not batches or length + added > MAX_PATHSPEC_CHARACTERS:
            batches.append([])
            length = 0

        batches[-1].extend(group)
        length += added

    return batches


def refusal(
    path: str,
) -> str | None:
    """Why the content of ``path`` is never requested, or None if it may be.

    This judges the name alone; ``paths_of_secret_changes`` finds the files that
    came from a secret one.
    """

    posix = PurePosixPath(path)

    if ":" in path or "\\" in path or posix.is_absolute() or ".." in posix.parts:
        # ``:`` would let ``0:.env`` or ``HEAD:.env`` through as git
        # revision syntax; ``..`` and Windows' ``\`` hide the real file name.
        return f"{path} is not a plain repository-relative path"

    # Windows ignores spaces and dots at the end: ``.env `` opens ``.env``.
    if is_secret_like_name(posix.name.rstrip(" .")):
        return f"{path} looks like a secret file and is never read"

    return None


def hooks_dir(
    repo: Path,
) -> Path:
    """Return the directory where git looks for hooks.

    Honours worktrees and ``core.hooksPath``.
    """

    located = Path(run_git(repo, ["rev-parse", "--git-path", "hooks"]).strip())

    return located if located.is_absolute() else repo / located


def _decode(
    data: bytes,
) -> str:
    """Bytes that are not UTF-8 are kept, so that a path can be given back to git
    as it was. ``report.safe_text`` replaces them when something is shown."""

    return data.decode("utf-8", errors="surrogateescape")


def _encode(text: str) -> bytes:
    return text.encode("utf-8", errors="surrogateescape")


_SOURCE_PATHS = tuple(
    f":(icase)*.{ending}"
    for ending in ("py", "ts", "tsx", "js", "jsx", "mts", "cts", "mjs", "cjs")
)


_BLOB_ID = re.compile(rb"\b(?:[0-9a-f]{64}|[0-9a-f]{40})\b")


@dataclass(frozen=True)
class Found:
    paths: list[str]
    unread: set[str]
    """The blob ids of files that git could not search: a partial clone lacks them."""


def grep_index(
    repo: Path,
    words: list[str],
    *,
    leave_out: Iterable[str] = (),
) -> Found:
    """The staged source files that hold one of ``words``, by path only.

    The words are looked for as they are, and as whole words, also in files that
    count as binary: an attribute can say that of any file. ``leave_out`` names
    the files that git must not open, which is where the secret ones go.
    """

    options = [
        "grep", "--cached", "-l", "-w", "-F", "-z",
        "--no-color", "--no-textconv", "--no-recurse-submodules",
    ]  # fmt: skip
    paths = ["--", *_SOURCE_PATHS, *(_exclude(path) for path in leave_out)]
    found: set[str] = set()
    unread: set[str] = set()

    for batch in _batches([["-e", word] for word in dict.fromkeys(words)]):
        done = _run(repo, [*options, *batch, *paths])
        # The message can be in any language, but it names the blob.
        missing = {blob.decode("ascii") for blob in _BLOB_ID.findall(done.stderr)}

        # 1 says that nothing was found, or that a file could not be read.
        if done.returncode > 1 or done.returncode and done.stderr and not missing:
            raise _failed(options, done.stderr)

        found.update(filter(None, _decode(done.stdout).split("\0")))
        unread |= missing

    return Found(sorted(found), unread)


def untracked_files(
    repo: Path,
) -> list[str]:
    """The files that git neither tracks nor ignores, by name only."""

    listing = run_git(repo, ["ls-files", "--others", "--exclude-standard", "-z"])

    # A name that ends with a slash is another repository.
    return [path for path in listing.split("\0") if path and not path.endswith("/")]
