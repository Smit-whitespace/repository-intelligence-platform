import os
import subprocess
from pathlib import Path

import pytest

from app.review.git import GitError
from tests.review.conftest import git
from app.review.toplevel import NotRepositoryTopError, require_repository_top


def test_the_top_folder_of_a_repository_is_accepted(repo: Path) -> None:
    assert require_repository_top(repo) == repo.resolve()


def test_a_subfolder_is_refused_and_the_top_folder_is_named(repo: Path) -> None:
    (repo / "sub").mkdir()

    with pytest.raises(NotRepositoryTopError) as refused:
        require_repository_top(repo / "sub")

    assert refused.value.top == repo.resolve()
    assert str(repo.resolve()) in str(refused.value)
    assert isinstance(refused.value, GitError)


def test_a_folder_outside_any_repository_is_a_git_error(tmp_path: Path) -> None:
    # tmp_path sits under no repository on a normal machine; skip if it does not.
    outside = tmp_path / "plain"
    outside.mkdir()

    try:
        require_repository_top(outside)
    except NotRepositoryTopError:
        pytest.skip("the temporary folder is inside a git repository")
    except GitError:
        return
    pytest.fail("expected a GitError")


@pytest.mark.skipif(os.name != "nt", reason="paths differ by case only on Windows")
def test_letter_case_does_not_matter_on_windows(repo: Path) -> None:
    assert require_repository_top(Path(str(repo).swapcase())) == repo.resolve()


def test_a_linked_worktree_is_the_top_of_its_own_checkout(repo: Path, tmp_path: Path) -> None:
    (repo / "a.txt").write_text("x\n", encoding="utf-8")
    git(repo, "add", "a.txt")
    git(repo, "commit", "-q", "-m", "first")
    linked = tmp_path / "linked"
    git(repo, "worktree", "add", "-q", str(linked))

    assert require_repository_top(linked) == linked.resolve()

    (linked / "sub").mkdir()
    with pytest.raises(NotRepositoryTopError) as refused:
        require_repository_top(linked / "sub")
    assert refused.value.top == linked.resolve()


def _link(target: Path, link: Path) -> None:
    """A symlink, or on Windows a junction; skip the test where neither can be made."""

    try:
        link.symlink_to(target, target_is_directory=True)
        return
    except (OSError, NotImplementedError):
        pass
    if os.name == "nt":
        made = subprocess.run(
            ["cmd", "/c", "mklink", "/J", str(link), str(target)], capture_output=True, check=False
        )
        if made.returncode == 0:
            return
    pytest.skip("this system cannot make a link to a folder")


def test_a_link_to_the_top_folder_is_the_top_folder(repo: Path, tmp_path: Path) -> None:
    link = tmp_path / "link"
    _link(repo, link)

    assert require_repository_top(link) == repo.resolve()


def test_a_link_to_a_subfolder_is_still_a_subfolder(repo: Path, tmp_path: Path) -> None:
    (repo / "sub").mkdir()
    link = tmp_path / "link"
    _link(repo / "sub", link)

    with pytest.raises(NotRepositoryTopError) as refused:
        require_repository_top(link)
    assert refused.value.top == repo.resolve()
