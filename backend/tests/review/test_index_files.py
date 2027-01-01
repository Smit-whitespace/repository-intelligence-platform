import os
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from app.review import git as review_git
from app.review import index_files
from app.review.git import GitError, has_head, run_git_bytes
from app.review.index_files import (
    MAX_SOURCE_BYTES,
    BlobReader,
    list_tracked,
    read_blobs,
    read_many,
    tracked_paths,
    unstaged_removed_lines,
)
from tests.review.conftest import git

CANARY = "RIP_CANARY_" + "81d2f0"

Stage = Callable[[dict[str, str]], None]


class Calls:
    """Every command RIP gives to git, with what it was sent and what it returned."""

    def __init__(self) -> None:
        self.made: list[tuple[list[str], bytes, bytes]] = []

    def with_argument(self, argument: str) -> list[tuple[list[str], bytes, bytes]]:
        return [call for call in self.made if argument in call[0]]

    @property
    def sent(self) -> bytes:
        return b"\n".join(" ".join(command).encode() + b"\n" + stdin for command, stdin, _ in self.made)

    @property
    def returned(self) -> bytes:
        return b"\n".join(output for _, _, output in self.made)


@pytest.fixture
def calls(monkeypatch: pytest.MonkeyPatch) -> Calls:
    recorded = Calls()
    real_run = subprocess.run

    def recording(*args: Any, **kwargs: Any) -> Any:
        result = real_run(*args, **kwargs)
        if args[0][1] != "-C":  # not the test's own git
            recorded.made.append((args[0], kwargs.get("input") or b"", result.stdout))
        return result

    monkeypatch.setattr(review_git.subprocess, "run", recording)
    return recorded


def _output(repo: Path, *args: str, stdin: bytes | None = None) -> str:
    done = subprocess.run(
        ["git", "-C", str(repo), *args], check=True, capture_output=True, input=stdin
    )
    return done.stdout.decode().strip()


def _commit(repo: Path) -> None:
    git(repo, "commit", "-q", "-m", "commit")


def _stage_bytes(repo: Path, name: str, content: bytes) -> None:
    """Stage exact bytes, whatever the machine's line-ending settings are."""

    blob = _output(repo, "hash-object", "-w", "--stdin", stdin=content)
    git(repo, "update-index", "--add", "--cacheinfo", f"100644,{blob},{name}")


def test_a_file_staged_in_part_is_read_as_staged(repo: Path, stage: Stage) -> None:
    stage({"a.py": "x = 1\n"})
    _commit(repo)
    stage({"a.py": "x = 2\n"})
    (repo / "a.py").write_text("x = 3\n", encoding="utf-8")

    assert read_many(repo, ["a.py"], "index") == {"a.py": "x = 2\n"}
    assert read_many(repo, ["a.py"], "HEAD") == {"a.py": "x = 1\n"}


def test_added_and_deleted_files_are_in_one_version_only(repo: Path, stage: Stage) -> None:
    stage({"old.py": "x = 1\n"})
    _commit(repo)
    git(repo, "rm", "-q", "old.py")
    stage({"new.py": "y = 1\n"})

    assert tracked_paths(repo, "HEAD") == ["old.py"]
    assert tracked_paths(repo, "index") == ["new.py"]
    both = ["old.py", "new.py"]
    assert read_many(repo, both, "HEAD") == {"old.py": "x = 1\n"}
    assert read_many(repo, both, "index") == {"new.py": "y = 1\n"}


def test_no_commit_yet(repo: Path, stage: Stage) -> None:
    stage({"a.py": "x = 1\n"})

    assert not has_head(repo)
    assert tracked_paths(repo, "HEAD") == []
    assert read_many(repo, ["a.py"], "HEAD") == {}
    assert tracked_paths(repo, "index") == ["a.py"]

    _commit(repo)

    assert has_head(repo)


def test_a_folder_that_is_not_a_repository_is_an_error(tmp_path: Path) -> None:
    with pytest.raises(GitError):
        has_head(tmp_path)
    with pytest.raises(GitError):
        tracked_paths(tmp_path, "HEAD")
    with pytest.raises(GitError):
        tracked_paths(tmp_path, "index")


@pytest.mark.parametrize("version", ["index", "HEAD"])
def test_secret_files_are_never_listed_or_requested(
    repo: Path, stage: Stage, calls: Calls, version: index_files.Version
) -> None:
    secrets = [".env", "certs/server.pem", "conf/.ENV.local"]
    stage({"a.py": "x = 1\n", **{name: f"{CANARY} {name}\n" for name in secrets}})
    _commit(repo)
    blobs = [_output(repo, "rev-parse", f":{name}") for name in secrets]
    calls.made.clear()

    assert tracked_paths(repo, version) == ["a.py"]
    assert read_many(repo, [*secrets, "a.py"], version) == {"a.py": "x = 1\n"}

    assert calls.with_argument("--batch")
    assert all(name.encode() not in calls.sent for name in secrets)
    assert all(blob.encode() not in calls.sent for blob in blobs)
    assert CANARY.encode() not in calls.returned


@pytest.mark.parametrize(
    "path",
    [".env", "keys/server.pem", "0:.env", "HEAD:.env", "/x", "sub/../.env", "a.py\n.env", "a\nb.py"]
    + ["config\\.env", "src\\a.py", "x/.env ", "x/.env.", "server.pem. ."],
)
def test_refused_paths_never_start_git(repo: Path, stage: Stage, calls: Calls, path: str) -> None:
    stage({"a.py": "x = 1\n", ".env": CANARY})

    assert read_many(repo, [path], "index") == {}
    assert unstaged_removed_lines(repo, [path]) == {}
    assert calls.made == []


@pytest.mark.parametrize("version", ["index", "HEAD"])
def test_links_and_submodules_are_left_out(
    repo: Path, stage: Stage, calls: Calls, version: index_files.Version
) -> None:
    stage({"a.py": "x = 1\n"})
    _commit(repo)
    link = _output(repo, "hash-object", "-w", "--stdin", stdin=b"../outside.py")
    commit = _output(repo, "rev-parse", "HEAD")
    git(repo, "update-index", "--add", "--cacheinfo", f"120000,{link},link.py")
    git(repo, "update-index", "--add", "--cacheinfo", f"160000,{commit},module")
    _commit(repo)
    calls.made.clear()

    assert tracked_paths(repo, version) == ["a.py"]
    assert list(read_many(repo, ["a.py", "link.py", "module"], version)) == ["a.py"]
    assert link.encode() not in calls.sent
    assert commit.encode() not in calls.sent


def test_an_executable_file_is_a_regular_file(repo: Path, stage: Stage) -> None:
    stage({"run.py": "x = 1\n"})
    git(repo, "update-index", "--chmod=+x", "run.py")

    assert read_many(repo, tracked_paths(repo, "index"), "index") == {"run.py": "x = 1\n"}


@pytest.mark.parametrize("version", ["index", "HEAD"])
def test_names_with_spaces_and_other_letters(
    repo: Path, stage: Stage, version: index_files.Version
) -> None:
    files = {"dir with space/tëst file.py": "x = 'é'\n", "日本.py": "y = 1\n", "odd [a].py": "z = 1\n"}
    stage(files)
    _commit(repo)

    assert sorted(tracked_paths(repo, version)) == sorted(files)
    assert read_many(repo, files, version) == files


def test_contents_that_look_like_git_output(repo: Path) -> None:
    tricky = {
        "header.py": b"0123456789012345678901234567890123456789 blob 3\nabc\n",
        "missing.py": b"a.py missing\n\n\n",
        "empty.py": b"",
        "no_newline.py": b"x = 1",
        "crlf.py": b"x = 1\r\ny = 2\r\n",
        "same.py": b"x = 1",
    }
    for name, content in tricky.items():
        _stage_bytes(repo, name, content)

    assert read_many(repo, tricky, "index") == {
        name: content.decode() for name, content in tricky.items()
    }


def test_other_encodings_binary_and_missing_files(repo: Path) -> None:
    _stage_bytes(repo, "latin.py", "x = 'café'\n".encode("latin-1"))
    _stage_bytes(repo, "early.bin", b"a" * 7_999 + b"\0")
    _stage_bytes(repo, "late.py", b"a" * 8_000 + b"\0")

    texts = read_many(repo, ["latin.py", "early.bin", "late.py", "gone.py"], "index")

    assert texts == {"latin.py": "x = 'caf\ufffd'\n", "late.py": "a" * 8_000 + "\0"}


def test_a_file_that_is_too_large_is_never_loaded(repo: Path, calls: Calls) -> None:
    _stage_bytes(repo, "limit.py", b"a" * MAX_SOURCE_BYTES)
    _stage_bytes(repo, "large.py", b"b" * (MAX_SOURCE_BYTES + 1))

    assert list(read_many(repo, ["limit.py", "large.py"], "index")) == ["limit.py"]
    assert b"bbbb" not in calls.returned


def test_many_files_start_one_content_process(repo: Path, calls: Calls) -> None:
    # Over 2 MB of output: more than any pipe holds.
    files = {f"src/module{n:03}.py": f"x = {n}\n" + "# filler\n" * 1_000 for n in range(300)}
    for name, text in files.items():
        (repo / name).parent.mkdir(exist_ok=True)
        (repo / name).write_text(text, encoding="utf-8", newline="\n")
    git(repo, "add", ".")

    assert read_many(repo, files, "index") == files
    assert len(calls.with_argument("--batch")) == 1
    assert len(calls.made) <= 4


def test_nothing_to_read_starts_no_content_process(repo: Path, stage: Stage, calls: Calls) -> None:
    stage({"a.py": "x = 1\n"})

    assert read_many(repo, [], "index") == {}
    assert read_many(repo, ["gone.py"], "index") == {}
    assert calls.with_argument("--batch") == []


@pytest.mark.parametrize(
    "answer",
    [b"", b"no header", b"%s blob 50\nshort\n", b"%s blob 2\nabcd\n", b"%s blob x\nab\n"],
    ids=["nothing", "no-header", "cut-short", "wrong-size", "no-size"],
)
def test_an_unexpected_answer_is_a_git_error(
    repo: Path, stage: Stage, monkeypatch: pytest.MonkeyPatch, answer: bytes
) -> None:
    stage({"a.py": "x = 1\n"})
    blob = _output(repo, "rev-parse", ":a.py").encode()

    def answering(repo: Path, args: list[str], stdin: bytes | None = None) -> bytes:
        if "--batch" in args:
            return answer.replace(b"%s", blob)
        return run_git_bytes(repo, args, stdin)

    monkeypatch.setattr(index_files, "run_git_bytes", answering)

    with pytest.raises(GitError, match="unexpected format"):
        read_many(repo, ["a.py"], "index")


def test_one_reader_answers_like_separate_commands(
    repo: Path, stage: Stage, monkeypatch: pytest.MonkeyPatch
) -> None:
    stage({"a.py": "x = 1\n", "empty.py": "", "last.py": "no end", "same.py": "x = 1\n"})
    _stage_bytes(repo, "header.py", b"0" * 40 + b" blob 5\n\nabc\n")
    _stage_bytes(repo, "binary.py", b"a\0b")
    _stage_bytes(repo, "large.py", b"x" * (MAX_SOURCE_BYTES + 1))
    _stage_bytes(repo, "limit.py", b"x" * MAX_SOURCE_BYTES)
    wanted = list_tracked(repo, "index").blobs | {"gone.py": "1" * 40}
    started: list[Any] = []
    real_start = index_files.start_git

    def counted(*args: Any) -> Any:
        started.append(real_start(*args))
        return started[-1]

    monkeypatch.setattr(index_files, "start_git", counted)

    with BlobReader(repo) as reader:
        assert read_blobs(repo, wanted, reader) == read_blobs(repo, wanted)
        assert read_blobs(repo, {}, reader).texts == {}
        assert read_blobs(repo, {"b.py": wanted["a.py"]}, reader).texts == {"b.py": "x = 1\n"}

    # Only the file that is too large ends a process.
    assert len(started) <= 2
    assert all(process.poll() is not None for process in started)


def test_a_reader_whose_git_stops_is_a_git_error(repo: Path, stage: Stage) -> None:
    stage({"a.py": "x = 1\n"})
    wanted = list_tracked(repo, "index").blobs

    with BlobReader(repo) as reader:
        read_blobs(repo, wanted, reader)
        assert reader._process is not None
        reader._process.kill()
        reader._process.wait()

        with pytest.raises(GitError):
            read_blobs(repo, wanted, reader)

        # The next one starts git again.
        assert read_blobs(repo, wanted, reader).texts == {"a.py": "x = 1\n"}


def test_a_reader_without_git_is_a_git_error(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("PATH", "")

    with BlobReader(repo) as reader, pytest.raises(GitError, match="git"):
        reader.read(["1" * 40])


def test_the_index_named_in_the_environment_is_used(
    repo: Path, stage: Stage, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    stage({"a.py": "x = 1\n"})
    monkeypatch.setenv("GIT_INDEX_FILE", str(tmp_path / "second_index"))
    stage({"b.py": "y = 1\n"})

    assert tracked_paths(repo, "index") == ["b.py"]
    assert read_many(repo, ["a.py", "b.py"], "index") == {"b.py": "y = 1\n"}


def test_a_conflicted_file_is_left_out(repo: Path, stage: Stage) -> None:
    stage({"a.py": "x = 1\n", "b.py": "y = 1\n"})
    blob = _output(repo, "rev-parse", ":a.py")
    entries = "".join(f"100644 {blob} {number}\ta.py\n" for number in (1, 2, 3))
    git(repo, "rm", "-q", "--cached", "a.py")
    _output(repo, "update-index", "--index-info", stdin=entries.encode())

    assert tracked_paths(repo, "index") == ["b.py"]
    assert read_many(repo, ["a.py", "b.py"], "index") == {"b.py": "y = 1\n"}
    assert unstaged_removed_lines(repo, ["a.py"]) == {}


def test_unstaged_removed_lines_are_index_lines(repo: Path, stage: Stage) -> None:
    stage(
        {
            "a b.py": "one\ntwo\nthree\nfour\nfive\n",
            "added.py": "one\ntwo\n",
            "gone.py": "one\ntwo\n",
            "same.py": "one\n",
        }
    )
    _commit(repo)
    stage({"a b.py": "zero\none\ntwo\nthree\nfour\nfive\n"})
    # Lines 3 and 6 of the staged version change; a line above them moves them.
    (repo / "a b.py").write_text("new\nzero\none\nTWO\nthree\nfour\n", encoding="utf-8")
    (repo / "added.py").write_text("one\nmore\ntwo\n", encoding="utf-8")
    (repo / "gone.py").unlink()

    changed = unstaged_removed_lines(repo, ["a b.py", "added.py", "gone.py", "same.py"])

    assert changed == {"a b.py": {3, 6}, "gone.py": {1, 2}}


def test_unstaged_removed_lines_answers_only_for_the_paths_asked(
    repo: Path, stage: Stage, calls: Calls, monkeypatch: pytest.MonkeyPatch
) -> None:
    names = [f"m{n}.py" for n in range(12)]
    stage({**{name: "x = 1\n" for name in names}, "m[0-9].py": "x = 1\n", ".env": "A=1\n"})
    for name in (*names, "m[0-9].py", ".env"):
        (repo / name).write_text(f"{CANARY}\n" if name == ".env" else "x = 2\n", encoding="utf-8")
    monkeypatch.setattr(review_git, "MAX_PATHSPEC_CHARACTERS", 60)

    assert unstaged_removed_lines(repo, ["m[0-9].py", ".env"]) == {"m[0-9].py": {1}}
    assert unstaged_removed_lines(repo, names) == {name: {1} for name in names}
    assert CANARY.encode() not in calls.returned


def test_unstaged_removed_lines_of_a_name_that_is_now_a_folder(
    repo: Path, stage: Stage, calls: Calls
) -> None:
    # git reads ``conf`` as a folder too, so it would also name ``conf/.env``.
    stage({"conf/.env": f"{CANARY}\n"})
    (repo / "conf/.env").write_text("changed\n", encoding="utf-8")

    assert unstaged_removed_lines(repo, ["conf"]) == {}
    assert CANARY.encode() not in calls.returned


def test_unstaged_removed_lines_ignores_the_users_diff_settings(repo: Path, stage: Stage) -> None:
    stage({"a.py": "one\ntwo\n"})
    for name, value in (
        ("diff.mnemonicPrefix", "true"),
        ("diff.noprefix", "true"),
        ("diff.external", "false"),
        ("color.diff", "always"),
    ):
        git(repo, "config", name, value)
    (repo / "a.py").write_text("one\n2\n", encoding="utf-8")

    assert unstaged_removed_lines(repo, ["a.py"]) == {"a.py": {2}}


SECRET_LINES = "".join(f"{CANARY}_{n}={n}\n" for n in range(12))


@pytest.mark.parametrize("change", ["rename", "edited rename", "copy", "copied to a secret"])
def test_a_file_that_came_from_a_secret_is_never_requested(
    repo: Path, stage: Stage, calls: Calls, change: str
) -> None:
    stage({"a.py": "x = 1\n", "settings.txt" if "to a" in change else ".env": SECRET_LINES})
    _commit(repo)
    if change == "copied to a secret":
        stage({"settings.txt": SECRET_LINES + "more\n", ".env": SECRET_LINES})
    elif change == "copy":
        stage({".env": SECRET_LINES + "more\n", "settings.txt": SECRET_LINES})
    else:
        git(repo, "mv", ".env", "settings.txt")
        if change == "edited rename":
            stage({"settings.txt": SECRET_LINES + "more\n"})
    blob = _output(repo, "rev-parse", ":settings.txt")
    (repo / "settings.txt").write_text("changed\n", encoding="utf-8")
    calls.made.clear()

    assert tracked_paths(repo, "index") == ["a.py"]
    assert read_many(repo, ["settings.txt", "a.py"], "index") == {"a.py": "x = 1\n"}
    assert unstaged_removed_lines(repo, ["settings.txt", "a.py"]) == {}
    assert blob.encode() not in calls.sent
    assert CANARY.encode() not in calls.returned


def test_a_repository_whose_branch_is_damaged_is_an_error(repo: Path, stage: Stage) -> None:
    stage({"a.py": "x = 1\n"})
    _commit(repo)
    branch = repo / ".git" / _output(repo, "symbolic-ref", "HEAD")

    for damage in ("", "not a commit id\n"):
        branch.write_text(damage, encoding="utf-8")
        with pytest.raises(GitError):
            has_head(repo)
        with pytest.raises(GitError):
            tracked_paths(repo, "HEAD")


def test_a_new_branch_without_a_commit_has_no_head(repo: Path, stage: Stage) -> None:
    stage({"a.py": "x = 1\n"})
    _commit(repo)
    git(repo, "checkout", "-q", "--orphan", "area/new")
    (repo / ".git/refs/heads/area/new").mkdir(parents=True)  # git can leave empty folders

    assert not has_head(repo)


def test_names_that_hide_a_secret_are_not_listed(repo: Path, stage: Stage) -> None:
    stage({"a.py": "x = 1\n"})
    blob = _output(repo, "rev-parse", ":a.py")
    for name in ("config\\.env", "x/.env ", "y/.env."):
        git(
            repo, "-c", "core.protectNTFS=false",
            "update-index", "--add", "--cacheinfo", f"100644,{blob},{name}",
        )  # fmt: skip

    git(repo, "config", "core.protectNTFS", "false")
    assert len(_output(repo, "ls-files").splitlines()) == 4
    assert tracked_paths(repo, "index") == ["a.py"]


def test_unstaged_removed_lines_never_runs_a_filter(
    repo: Path, stage: Stage, tmp_path: Path
) -> None:
    names = ["plain.py", "touched.py", "marked.py", "broken.py"]
    stage({name: "one\ntwo\n" for name in names})
    stage({".gitattributes": "marked.py filter=mark\nbroken.py filter=broken\n"})
    marker = tmp_path / "filter_ran"
    git(repo, "config", "filter.mark.clean", f"touch '{marker.as_posix()}'; cat")
    git(repo, "config", "filter.broken.clean", "rip-no-such-tool")
    git(repo, "config", "filter.broken.required", "true")
    for name in names:
        text = "one\ntwo\n" if name == "touched.py" else "one\n2\n"
        (repo / name).write_text(text, encoding="utf-8", newline="\n")

    assert unstaged_removed_lines(repo, names) == {"plain.py": {2}}
    assert not marker.exists()


def test_unstaged_removed_lines_runs_no_filter_of_a_file_not_asked_about(
    repo: Path, stage: Stage, tmp_path: Path
) -> None:
    git(repo, "config", "core.autocrlf", "false")
    for name in ("touched.py", "marked.py"):
        (repo / name).write_bytes(b"one\ntwo\n")
        git(repo, "add", name)
    stage({".gitattributes": "marked.py filter=mark\n"})
    marker = tmp_path / "filter_ran"
    git(repo, "config", "filter.mark.clean", f"touch '{marker.as_posix()}'; cat")
    # A file with a new time but the same content makes git refresh its index,
    # and a change that keeps the size makes that refresh compare the content.
    (repo / "marked.py").write_bytes(b"one\nTWO\n")
    for name in ("touched.py", "marked.py"):
        os.utime(repo / name, (1_000_000_000, 1_000_000_000))

    assert unstaged_removed_lines(repo, ["touched.py"]) == {}
    assert not marker.exists()


def _link_folder(link: Path, target: Path) -> None:
    """A symlink, or on Windows a junction; skip the test where neither can be made."""

    if sys.platform == "win32":
        subprocess.run(
            ["cmd", "/c", "mklink", "/J", str(link), str(target)], capture_output=True, check=False
        )
    else:
        link.symlink_to(target, target_is_directory=True)
    if not link.exists():
        pytest.skip("folder links cannot be created here")


def test_unstaged_removed_lines_never_follows_a_linked_folder(
    repo: Path, stage: Stage, calls: Calls, tmp_path: Path
) -> None:
    stage({"a.py": "x = 1\n", "src/deep/b.py": "x = 1\n"})
    outside = tmp_path / "outside"
    (outside / "deep").mkdir(parents=True)
    (outside / "deep/b.py").write_text(f"{CANARY}\n", encoding="utf-8")
    (repo / "src").rename(tmp_path / "moved")
    _link_folder(repo / "src", outside)
    (repo / "a.py").write_text("x = 2\n", encoding="utf-8")

    assert unstaged_removed_lines(repo, ["a.py", "src/deep/b.py"]) == {"a.py": {1}}
    assert CANARY.encode() not in calls.returned


def test_unstaged_removed_lines_never_follows_a_linked_file(
    repo: Path, stage: Stage, calls: Calls, tmp_path: Path
) -> None:
    stage({"a.py": "one\ntwo\n"})
    outside = tmp_path / "outside.py"
    outside.write_text(f"{CANARY}\n", encoding="utf-8")
    (repo / "a.py").unlink()
    try:
        (repo / "a.py").symlink_to(outside)
    except OSError:
        pytest.skip("file links cannot be created here")

    assert unstaged_removed_lines(repo, ["a.py"]) == {"a.py": {1, 2}}
    assert CANARY.encode() not in calls.returned
