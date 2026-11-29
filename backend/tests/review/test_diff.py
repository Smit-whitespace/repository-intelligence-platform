from app.review.diff import DiffLine, parse_diff


def test_line_numbers_for_added_and_removed() -> None:
    text = (
        "diff --git a/app.py b/app.py\n"
        "index 111..222 100644\n"
        "--- a/app.py\n"
        "+++ b/app.py\n"
        "@@ -10,3 +10,4 @@ def f():\n"
        " keep1\n"
        "-old\n"
        "+new1\n"
        "+new2\n"
        " keep2\n"
    )
    [file] = parse_diff(text)
    assert file.path == "app.py"
    assert file.old_path is None
    [hunk] = file.hunks
    assert hunk.lines == (
        DiffLine("context", 10, "keep1"),
        DiffLine("removed", 11, "old"),
        DiffLine("added", 11, "new1"),
        DiffLine("added", 12, "new2"),
        DiffLine("context", 13, "keep2"),
    )


def test_hunk_header_without_counts_and_multiple_hunks() -> None:
    text = (
        "diff --git a/x.py b/x.py\n--- a/x.py\n+++ b/x.py\n"
        "@@ -1 +1 @@\n-a\n+b\n"
        "@@ -20,2 +20,2 @@\n c\n-d\n+e\n"
    )
    [file] = parse_diff(text)
    assert len(file.hunks) == 2
    assert file.hunks[0].lines == (
        DiffLine("removed", 1, "a"),
        DiffLine("added", 1, "b"),
    )
    assert file.hunks[1].lines[1] == DiffLine("removed", 21, "d")
    assert file.hunks[1].lines[2] == DiffLine("added", 21, "e")


def test_rename_with_changes() -> None:
    text = (
        "diff --git a/old name.py b/new name.py\n"
        "similarity index 80%\n"
        "rename from old name.py\n"
        "rename to new name.py\n"
        "--- a/old name.py\n"
        "+++ b/new name.py\n"
        "@@ -1,1 +1,2 @@\n"
        " a\n"
        "+b\n"
    )
    [file] = parse_diff(text)
    assert file.path == "new name.py"
    assert file.old_path == "old name.py"
    assert file.hunks[0].lines[1] == DiffLine("added", 2, "b")


def test_pure_rename_without_hunks() -> None:
    text = (
        "diff --git a/a.py b/b.py\nsimilarity index 100%\n"
        "rename from a.py\nrename to b.py\n"
    )
    [file] = parse_diff(text)
    assert (file.path, file.old_path, file.hunks) == ("b.py", "a.py", ())


def test_deleted_file() -> None:
    text = (
        "diff --git a/gone.py b/gone.py\n"
        "deleted file mode 100644\n"
        "index 111..000\n"
        "--- a/gone.py\n"
        "+++ /dev/null\n"
        "@@ -1,2 +0,0 @@\n"
        "-one\n"
        "-two\n"
    )
    [file] = parse_diff(text)
    assert file.is_deleted
    assert file.path == "gone.py"
    assert [(ln.side, ln.number) for ln in file.hunks[0].lines] == [
        ("removed", 1),
        ("removed", 2),
    ]


def test_submodule_and_binary_entries() -> None:
    text = (
        "diff --git a/img.png b/img.png\n"
        "index 111..222 100644\n"
        "Binary files a/img.png and b/img.png differ\n"
        "diff --git a/sub b/sub\n"
        "index 111..222 160000\n"
        "--- a/sub\n"
        "+++ b/sub\n"
        "@@ -1 +1 @@\n"
        "-Subproject commit aaa\n"
        "+Subproject commit bbb\n"
    )
    img, sub = parse_diff(text)
    assert img.is_binary and not img.is_submodule
    assert img.path == "img.png"
    assert sub.is_submodule and not sub.is_binary
    assert sub.hunks == ()


def test_mode_only_entry_uses_header_path() -> None:
    text = "diff --git a/run.sh b/run.sh\nold mode 100644\nnew mode 100755\n"
    [file] = parse_diff(text)
    assert file.path == "run.sh"
    assert file.hunks == ()


def test_crlf_lines_are_matched_without_cr() -> None:
    text = (
        "diff --git a/w.py b/w.py\n--- a/w.py\n+++ b/w.py\n"
        "@@ -1 +1 @@\r\n-y = 0\r\n+x = 1\r\n"
    )
    [file] = parse_diff(text)
    assert file.hunks[0].lines[1] == DiffLine("added", 1, "x = 1")
    assert file.hunks[0].lines[0].text == "y = 0"


def test_no_newline_marker_ignored() -> None:
    text = (
        "diff --git a/n.py b/n.py\n--- a/n.py\n+++ b/n.py\n"
        "@@ -1 +1 @@\n-a\n\\ No newline at end of file\n+b\n"
        "\\ No newline at end of file\n"
    )
    [file] = parse_diff(text)
    assert [ln.text for ln in file.hunks[0].lines] == ["a", "b"]


def test_content_resembling_headers_is_not_misparsed() -> None:
    text = (
        "diff --git a/d.md b/d.md\n--- a/d.md\n+++ b/d.md\n"
        "@@ -1 +1 @@\n"
        "--- a/not-a-header\n"
        "+++ b/not-a-header\n"
    )
    [file] = parse_diff(text)
    assert [ln.text for ln in file.hunks[0].lines] == [
        "-- a/not-a-header",
        "++ b/not-a-header",
    ]


def test_quoted_path_is_unquoted() -> None:
    text = (
        'diff --git "a/we\\"ird.py" "b/we\\"ird.py"\n'
        '--- "a/we\\"ird.py"\n+++ "b/we\\"ird.py"\n'
        "@@ -1 +1 @@\n-a\n+b\n"
    )
    [file] = parse_diff(text)
    assert file.path == 'we"ird.py'


def test_empty_text() -> None:
    assert parse_diff("") == []


def test_regular_file_mentioning_subproject_commit_is_not_a_submodule() -> None:
    text = (
        "diff --git a/notes.md b/notes.md\n"
        "index 111..222 100644\n"
        "--- a/notes.md\n"
        "+++ b/notes.md\n"
        "@@ -1 +1,2 @@\n"
        " intro\n"
        "+Subproject commit abc123\n"
    )
    [file] = parse_diff(text)
    assert not file.is_submodule
    assert file.hunks[0].lines[1] == DiffLine("added", 2, "Subproject commit abc123")


def test_added_submodule_is_recognised() -> None:
    text = (
        "diff --git a/vendor/lib b/vendor/lib\n"
        "new file mode 160000\n"
        "index 0000000..abc1234\n"
        "--- /dev/null\n"
        "+++ b/vendor/lib\n"
        "@@ -0,0 +1 @@\n"
        "+Subproject commit abc1234\n"
    )
    [file] = parse_diff(text)
    assert file.is_submodule and not file.is_deleted
    assert file.path == "vendor/lib"
    assert file.hunks == ()


def test_deleted_submodule_is_recognised() -> None:
    text = (
        "diff --git a/vendor/lib b/vendor/lib\n"
        "deleted file mode 160000\n"
        "index abc1234..0000000\n"
        "--- a/vendor/lib\n"
        "+++ /dev/null\n"
        "@@ -1 +0,0 @@\n"
        "-Subproject commit abc1234\n"
    )
    [file] = parse_diff(text)
    assert file.is_submodule and file.is_deleted
    assert file.path == "vendor/lib"
    assert file.hunks == ()
