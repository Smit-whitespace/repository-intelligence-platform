import hashlib
from collections.abc import Callable
from pathlib import Path

from app.review.diff import DiffLine, FileDiff, Hunk
from app.review.opinion.change import (
    build_change,
    changed_since,
    read_staged_change,
    versions,
)
from app.review.opinion.models import LeftOut, LeftOutReason
from tests.review.conftest import git

Stage = Callable[[dict[str, str]], None]

FAKE_KEY = "sk-" + "a1B2c3D4" * 6


def _noisy(salt: int, count: int = 60) -> str:
    """Lines that do not compress to a few tokens, so the size is predictable."""

    lines = []
    for n in range(count):
        digest = hashlib.sha256(f"{salt}-{n}".encode()).hexdigest()
        lines.append(f"v{n} = '{digest}'\n")
    return "".join(lines)


def _numbered(count: int) -> str:
    return "".join(f"line {n}\n" for n in range(1, count + 1))


def _commit(repo: Path, files: dict[str, str]) -> None:
    for name, content in files.items():
        target = repo / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
        git(repo, "add", name)
    git(repo, "commit", "-q", "-m", "base")


def _all_text(change) -> str:  # type: ignore[no-untyped-def]
    return "\n".join(p.text for p in change.parts) + "\n".join(
        e.text for e in change.excerpts.values()
    )


def _reasons(change) -> dict[str, LeftOutReason]:  # type: ignore[no-untyped-def]
    return {item.path: item.reason for item in change.left_out}


def test_one_line_edit_gives_short_excerpts_with_staged_numbers(repo: Path) -> None:
    _commit(repo, {"a.py": _numbered(100)})
    (repo / "a.py").write_text(
        _numbered(100).replace("line 50\n", "line fifty\n"), encoding="utf-8"
    )
    git(repo, "add", "a.py")

    change = read_staged_change(repo)

    assert change.files == ["a.py"]
    excerpts = list(change.excerpts.values())
    assert excerpts
    assert all(len(e.text.splitlines()) <= 12 for e in excerpts)
    holding = [e for e in excerpts if "+line fifty" in e.text.splitlines()]
    assert len(holding) == 1
    assert "-line 50" in "\n".join(e.text for e in excerpts)
    first, last = holding[0].start_line, holding[0].end_line
    assert first is not None and last is not None
    assert first <= 50 <= last
    assert holding[0].removed_start is None
    assert change.excerpts["E1"].label == "E1"
    assert "[E1]" in change.parts[0].text
    assert "File: a.py" in change.parts[0].text


def test_only_removed_lines_keep_the_committed_range(repo: Path) -> None:
    _commit(repo, {"a.py": "x = 1\n"})
    # A deleted file has nothing but removed lines.
    git(repo, "rm", "-q", "a.py")

    change = read_staged_change(repo)

    excerpt = change.excerpts["E1"]
    assert excerpt.start_line is None and excerpt.end_line is None
    assert (excerpt.removed_start, excerpt.removed_end) == (1, 1)
    assert excerpt.text == "-x = 1"
    assert "File: a.py (deleted)" in change.parts[0].text


def test_unstaged_edit_is_never_shown(repo: Path) -> None:
    _commit(repo, {"a.py": _numbered(30)})
    (repo / "a.py").write_text(
        _numbered(30).replace("line 3\n", "line staged\n"), encoding="utf-8"
    )
    git(repo, "add", "a.py")
    (repo / "a.py").write_text(
        _numbered(30).replace("line 3\n", "line staged\n").replace(
            "line 6\n", "line unstaged\n"
        ),
        encoding="utf-8",
    )

    change = read_staged_change(repo)

    assert "line staged" in _all_text(change)
    assert "unstaged" not in _all_text(change)
    assert "unstaged" not in "".join(versions(change, ["E1"]))


def test_secret_file_is_left_out_and_values_are_masked(repo: Path, stage: Stage) -> None:
    stage(
        {
            ".env": f"API_KEY={FAKE_KEY}\nSECRET_NOTE=hunter2hunter2\n",
            "config.py": f'client = "{FAKE_KEY}"\npassword = "correct-horse-battery"\n',
        }
    )

    change = read_staged_change(repo)

    assert _reasons(change)[".env"] is LeftOutReason.SECRET
    assert change.files == ["config.py"]
    everything = _all_text(change) + "".join(versions(change, list(change.excerpts)))
    assert FAKE_KEY not in everything
    assert "hunter2" not in everything
    assert "correct-horse-battery" not in everything
    assert "chars)" in change.parts[0].text


def test_source_comes_before_tests(repo: Path, stage: Stage) -> None:
    stage({"tests/test_a.py": "def test_a():\n    pass\n", "app.py": "x = 1\n"})

    change = read_staged_change(repo)

    assert change.files == ["app.py", "tests/test_a.py"]
    text = change.parts[0].text
    assert text.index("File: app.py") < text.index("File: tests/test_a.py")


def test_nine_parts_of_files_give_eight_parts_and_limit(repo: Path, stage: Stage) -> None:
    stage({f"m{n}.py": _noisy(n) for n in range(20)})

    change = read_staged_change(repo)

    assert len(change.parts) == 8
    limited = [i.path for i in change.left_out if i.reason is LeftOutReason.LIMIT]
    assert limited
    assert set(limited) | set(change.files) >= {f"m{n}.py" for n in range(20)}
    assert all(
        i.reason is LeftOutReason.LIMIT for i in change.left_out
    )


def test_a_file_that_fits_an_empty_part_starts_a_new_one(repo: Path, stage: Stage) -> None:
    stage({"a.py": _noisy(1), "b.py": _noisy(2), "c.py": _noisy(3)})

    change = read_staged_change(repo)

    assert [p.text.count("File: ") for p in change.parts] == [1, 1, 1]


def test_new_deleted_renamed_first_commit_crlf_and_bad_utf8(repo: Path) -> None:
    # First commit of the repository: there is no HEAD yet.
    (repo / "first.py").write_text("a = 1\r\nb = 2\r\n", encoding="utf-8", newline="")
    (repo / "bad.py").write_bytes(b"ok = 1\nbad = '\xff\xfe'\n")
    git(repo, "add", "first.py", "bad.py")

    change = read_staged_change(repo)

    assert set(change.files) == {"first.py", "bad.py"}
    assert "File: first.py (new file)" in change.parts[0].text
    assert "File: bad.py (new file)" in change.parts[0].text
    assert "+a = 1" in _all_text(change).splitlines()
    assert "+ok = 1" in _all_text(change).splitlines()
    assert "\r" not in _all_text(change)

    git(repo, "commit", "-q", "-m", "first")
    (repo / "old.py").write_text(_numbered(20), encoding="utf-8")
    git(repo, "add", "old.py")
    git(repo, "commit", "-q", "-m", "second")
    git(repo, "mv", "old.py", "new.py")
    (repo / "new.py").write_text(
        _numbered(20).replace("line 10\n", "line ten\n"), encoding="utf-8"
    )
    git(repo, "add", "new.py")

    renamed = read_staged_change(repo)

    assert renamed.files == ["new.py"]
    assert "File: new.py (was old.py)" in renamed.parts[0].text
    assert "+line ten" in _all_text(renamed)


def test_rename_without_changes_is_empty(repo: Path) -> None:
    _commit(repo, {"old.py": _numbered(20)})
    git(repo, "mv", "old.py", "new.py")

    change = read_staged_change(repo)

    assert change.parts == []
    assert _reasons(change) == {"new.py": LeftOutReason.EMPTY}


def test_skipped_kinds_are_named(repo: Path, stage: Stage) -> None:
    (repo / "pic.bin").write_bytes(b"\x00\x01\x02binary\x00")
    git(repo, "add", "pic.bin")
    stage(
        {
            "README.md": "# hi\n",
            "package-lock.json": "{}\n",
            "poetry.lock": "x\n",
            "dist/app.js": "var a = 1;\n",
            "real.py": "x = 1\n",
        }
    )

    change = read_staged_change(repo)

    assert change.files == ["real.py"]
    assert _reasons(change) == {
        "pic.bin": LeftOutReason.BINARY,
        "README.md": LeftOutReason.PROSE,
        "package-lock.json": LeftOutReason.LOCK,
        "poetry.lock": LeftOutReason.LOCK,
        "dist/app.js": LeftOutReason.GENERATED,
    }


def test_a_long_line_is_cut(repo: Path, stage: Stage) -> None:
    stage({"a.py": "x = '" + "z" * 1500 + "'\n"})

    change = read_staged_change(repo)

    text = change.excerpts["E1"].text
    assert text.endswith(" … (line cut)")
    assert len(text) == 1 + 200 + len(" … (line cut)")


def test_versions_split_old_and_new(repo: Path) -> None:
    _commit(repo, {"a.py": "a = 1\nb = 2\nc = 3\n"})
    (repo / "a.py").write_text("a = 1\nb = 20\nc = 3\n", encoding="utf-8")
    git(repo, "add", "a.py")

    change = read_staged_change(repo)
    before, after = versions(change, ["E1"])

    assert "b = 2" in before.splitlines() and "b = 20" not in before
    assert "b = 20" in after.splitlines() and "b = 2" not in after.splitlines()
    assert "a = 1" in before and "a = 1" in after
    assert versions(change, ["E99"]) == ("", "")


def test_changed_since(repo: Path) -> None:
    _commit(repo, {"a.py": _numbered(30), "b.py": _numbered(30)})
    (repo / "a.py").write_text(
        _numbered(30).replace("line 2\n", "line two\n"), encoding="utf-8"
    )
    git(repo, "add", "a.py")
    change = read_staged_change(repo)

    assert changed_since(repo, change) == set()

    (repo / "a.py").write_text(
        _numbered(30).replace("line 2\n", "line deux\n"), encoding="utf-8"
    )
    git(repo, "add", "a.py")

    assert changed_since(repo, change) == {"a.py"}


def test_build_change_is_pure_and_accepts_left_out() -> None:
    file = FileDiff(
        path="a.py",
        old_path=None,
        hunks=(Hunk((DiffLine("added", 1, "x = 1"),)),),
        is_binary=False,
        is_submodule=False,
        is_deleted=False,
    )
    given = [LeftOut(path=".env", reason=LeftOutReason.SECRET)]

    change = build_change([file], given)

    assert change.files == ["a.py"]
    assert change.left_out == given
    assert build_change([file]).left_out == []
    assert "_masked" not in change.model_dump()
