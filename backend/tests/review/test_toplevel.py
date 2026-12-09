import os
from pathlib import Path

import pytest

from app.review.git import GitError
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
