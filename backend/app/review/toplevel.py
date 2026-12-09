"""The check that a folder is the top of its git repository.

The staged-change review reads the whole index of one repository, so an entry
point that is tied to a folder (the MCP server, the HTTP route) must be tied to
the top of a repository. In a subfolder it would review changes outside the
folder the person chose.
"""

import os
from pathlib import Path

from app.review.git import GitError, repo_root


class NotRepositoryTopError(GitError):
    """The folder is inside a git repository but is not its top folder."""

    def __init__(self, folder: Path, top: Path) -> None:
        super().__init__(
            f"{folder} is not the top of its git repository. "
            f"Open the repository's top folder instead: {top}"
        )
        self.top = top


def require_repository_top(folder: Path) -> Path:
    """Return the top folder of ``folder``'s repository when ``folder`` is that top.

    Raises ``NotRepositoryTopError`` (naming the top folder) for a subfolder, and
    ``GitError`` when ``folder`` is in no repository or git cannot run.
    """

    resolved = folder.resolve()
    top = repo_root(resolved).resolve()
    # Windows paths differ by letter case alone, so compare them normalised.
    if os.path.normcase(str(resolved)) != os.path.normcase(str(top)):
        raise NotRepositoryTopError(resolved, top)
    return top
