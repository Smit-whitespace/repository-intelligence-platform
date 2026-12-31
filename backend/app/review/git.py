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
import subprocess
from collections.abc import Collection, Iterable
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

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
)


MAX_PATHSPEC_CHARACTERS = 20_000
"""The most characters of paths on one git command line. Windows allows
32,767 for the whole command."""

_WINDOWS_COMMAND_TOO_LONG = 206


class GitError(Exception):
    """Raised when git is missing or a git command fails.

    The message is written for the person running the command.
    """


@dataclass(frozen=True)
class StagedPath:
    """One path in the index that differs from ``HEAD``."""

    path: str
    """The path as staged (the new path for a rename or copy)."""

    status: str
    """Git's status: ``A``, ``M``, ``D``, ``R100``, ``C75``, ..."""

    old_path: str | None
    """Where a renamed or copied path came from, otherwise ``None``."""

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
    *,
    no_answer: int | None = None,
) -> bytes:
    """Run one git command in ``repo`` and return its standard output unchanged.

    ``stdin`` is sent while the output is read, so neither side can block the
    other however long both are. Raises ``GitError`` when git is not installed
    or exits non-zero, unless with ``no_answer`` and without a message: the
    code with which ``git grep``, for one, says that it found nothing.
    """

    try:
        completed = subprocess.run(
            ["git", *_SAFE_OPTIONS, *args],
            cwd=repo,
            env=_environment(),
            input=stdin,
            capture_output=True,
            check=False,
        )
    except OSError as error:
        raise _not_started(repo, error) from None

    is_answer = completed.returncode == 0 or (
        completed.returncode == no_answer and not completed.stderr
    )

    if not is_answer:
        detail = _decode(completed.stderr).strip()
        logger.debug("git %s failed: %s", args, detail)

        raise GitError(detail or f"git {args[0]} failed")

    return completed.stdout


def start_git(
    repo: Path,
    args: list[str],
) -> "subprocess.Popen[bytes]":
    """Start a git command that answers while it is being asked.

    Its messages are dropped. The caller ends it.
    """

    try:
        return subprocess.Popen(
            ["git", *_SAFE_OPTIONS, *args],
            cwd=repo,
            env=_environment(),
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
        )
    except OSError as error:
        raise _not_started(repo, error) from None


_PATH_SETTINGS = {
    "GIT_LITERAL_PATHSPECS",
    "GIT_GLOB_PATHSPECS",
    "GIT_NOGLOB_PATHSPECS",
    "GIT_ICASE_PATHSPECS",
}


def _environment() -> dict[str, str]:
    """The user's own, without what changes the meaning of the paths RIP names."""

    kept = {
        name: value for name, value in os.environ.items() if name.upper() not in _PATH_SETTINGS
    }
    return {**kept, "GIT_OPTIONAL_LOCKS": "0"}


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
    """List staged paths by name and status, without any content."""

    output = run_git(repo, ["diff", "--cached", "--name-status", "-z", "-M", "-C"])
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


def staged_diff(
    repo: Path,
    staged: list[StagedPath],
    context: int = 3,
    *,
    leave_out: Collection[StagedPath] = (),
) -> str:
    """Return the diff of ``staged``, which is what ``list_staged`` returned.

    Every secret-like path is left out, with the path a rename or copy came
    from, so its content is never requested from git; ``leave_out`` names more
    changes to treat the same way. ``context`` is the number of unchanged lines
    kept around each change.
    """

    left_out = {
        path
        for item in staged
        if is_secret_staged(item) or item in leave_out
        for path in item.paths
    }
    args = ["diff", "--cached", f"-U{int(context)}", "-M", "-C", *DIFF_OPTIONS]

    excluded = [_exclude(path) for path in sorted(left_out)]

    if not excluded:
        return run_git(repo, args)

    if _length(excluded) <= MAX_PATHSPEC_CHARACTERS:
        return run_git(repo, [*args, "--", *excluded])

    # Too many paths to leave out in one command: ask for the others by name.
    return "".join(
        run_git(repo, [*args, "--", *batch])
        for batch in _batches(_allowed_pathspecs(staged, left_out))
    )


def _exclude(path: str) -> str:
    return f":(exclude,literal){path}"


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
            *(f":(literal){path}" for path in group),
            *(_exclude(path) for parent in group for path in below.get(parent, [])),
        ]
        for group in unique.values()
    ]


def literal_pathspecs(paths: Iterable[str]) -> list[list[str]]:
    """Pathspecs that name exactly ``paths``, in batches that fit a command line."""

    return _batches([[f":(literal){path}"] for path in paths])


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


def read_staged_file(
    repo: Path,
    path: str,
    staged: Iterable[StagedPath],
) -> str:
    """Return a file's staged content (``git show :<path>``).

    Refuses secret-like paths, and paths that ``staged`` (what ``list_staged``
    returned) says came from one: their content is never requested.
    """

    reason = refusal(path)

    if reason is None and path in paths_of_secret_changes(staged):
        reason = f"{path} is part of a change to a secret file and is never read"

    if reason is not None:
        raise GitError(reason)

    return run_git(repo, ["show", f":{path}"])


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
    return data.decode("utf-8", errors="replace")


_SOURCE_PATHS = (
    "*.py",
    *(
        f":(icase)*.{ending}"
        for ending in ("ts", "tsx", "js", "jsx", "mts", "cts", "mjs", "cjs")
    ),
)


def grep_index(
    repo: Path,
    words: list[str],
    *,
    leave_out: Iterable[str] = (),
) -> list[str]:
    """The staged source files that hold one of ``words``, by path only.

    The words are looked for as they are, and as whole words, also in files that
    count as binary: an attribute can say that of any file. ``leave_out`` names
    the files that git must not open, which is where the secret ones go.
    """

    if not words:
        return []

    options = (
        "grep", "--cached", "-l", "-w", "-F", "-z",
        "--no-color", "--no-textconv", "--no-recurse-submodules",
    )  # fmt: skip
    paths = ["--", *_SOURCE_PATHS, *(_exclude(path) for path in leave_out)]
    found: set[str] = set()

    for batch in _batches([["-e", word] for word in dict.fromkeys(words)]):
        output = _decode(run_git_bytes(repo, [*options, *batch, *paths], no_answer=1))
        found.update(filter(None, output.split("\0")))

    return sorted(found)


def untracked_files(
    repo: Path,
) -> list[str]:
    """The files that git neither tracks nor ignores, by name only."""

    listing = run_git(repo, ["ls-files", "--others", "--exclude-standard", "-z"])

    # A name that ends with a slash is another repository.
    return [path for path in listing.split("\0") if path and not path.endswith("/")]
