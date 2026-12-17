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


# --- masking of names, arguments and key bodies -----------------------------

BODY_A = "MIIEvQIBADANBgkqhkiG9w0BAQEFAASCBKcwggSjAgEAAoIBAQC7VJTUt9Us8cKj"
BODY_B = "Mz9rWQ3xvB1kZpL0eYh2oN8uTqXcAaDfGhJkLmNpQrStUvWxYz0123456789abcd"
BODY_LAST = "xYz12+/Q=="
KEY_TEXT = (
    "-----BEGIN " + "PRIVATE KEY-----\n"
    + "\n".join([BODY_A, BODY_B, BODY_B[::-1], BODY_LAST])
    + "\n-----END " + "PRIVATE KEY-----\n"
)


def _seen(change) -> str:  # type: ignore[no-untyped-def]
    return _all_text(change) + "".join(versions(change, list(change.excerpts)))


def test_credential_in_a_file_name_is_masked_in_what_the_model_sees(
    repo: Path, stage: Stage
) -> None:
    stage({f"{FAKE_KEY}.py": "x = 1\n"})

    change = read_staged_change(repo)

    assert FAKE_KEY not in _seen(change)
    assert change.files == [f"{FAKE_KEY}.py"]  # stored paths stay real


def test_old_name_of_a_rename_is_masked(repo: Path) -> None:
    _commit(repo, {f"{FAKE_KEY}.py": _numbered(20)})
    git(repo, "mv", f"{FAKE_KEY}.py", "new.py")
    (repo / "new.py").write_text(_numbered(20).replace("line 5\n", "five\n"), encoding="utf-8")
    git(repo, "add", "new.py")

    assert FAKE_KEY not in _seen(read_staged_change(repo))


def test_masked_forms_of_secret_names(repo: Path, stage: Stage) -> None:
    secret = "Zq8" + "rT5vXw" * 4
    stage(
        {
            "a.py": (
                f'connect(host, password="{secret}1")\n'
                f"cfg = {{'api_key': '{secret}2', \"token\": \"{secret}3\"}}\n"
                f'self.secret_key = "{secret}4"; other_token = "{secret}5"\n'
                'token = request.headers["x"]\n'
                'password = "changeme"\n'
            ),
            "conf.ini": f"api_key = {secret}6\n",
            "conf.json": f'{{"password": "{secret}7"}}\n',
        }
    )

    change = read_staged_change(repo)
    seen = _seen(change)

    for n in range(1, 8):
        assert f"{secret}{n}" not in seen
    assert 'token = request.headers["x"]' in seen
    assert 'password = "changeme"' in seen


def test_private_key_body_is_masked_whole_and_in_pieces(repo: Path, stage: Stage) -> None:
    stage({"key.txt.py": 'KEY = """' + KEY_TEXT + '"""\n'})
    seen = _seen(read_staged_change(repo))
    for piece in (BODY_A, BODY_B, BODY_B[::-1], BODY_LAST):
        assert piece not in seen

    quoted = "KEY = (\n" + "".join(
        f'    "{line}\\n"\n' for line in KEY_TEXT.splitlines()
    ) + ")\n"
    (repo / "q.py").write_text(quoted, encoding="utf-8")
    git(repo, "add", "q.py")
    seen = _seen(read_staged_change(repo))
    for piece in (BODY_A, BODY_B, BODY_B[::-1], BODY_LAST):
        assert piece not in seen


def test_private_key_seen_from_the_middle_or_the_end_is_masked(repo: Path) -> None:
    middle = [BODY_A, BODY_B, BODY_B[::-1], BODY_A[::-1]]
    key = "\n".join(
        ["-----BEGIN " + "PRIVATE KEY-----", *middle, BODY_LAST, "-----END " + "PRIVATE KEY-----", ""]
    )
    _commit(repo, {"k.pem.py": key})
    # Change a line far from both ends: the hunk shows only the middle.
    padded = ["-----BEGIN " + "PRIVATE KEY-----"] + [BODY_A] * 30 + [BODY_LAST, "-----END " + "PRIVATE KEY-----", ""]
    (repo / "k.pem.py").write_text("\n".join(padded), encoding="utf-8")
    git(repo, "add", "k.pem.py")
    git(repo, "commit", "-q", "-m", "padded")
    edited = padded.copy()
    edited[15] = BODY_B
    (repo / "k.pem.py").write_text("\n".join(edited), encoding="utf-8")
    git(repo, "add", "k.pem.py")
    seen = _seen(read_staged_change(repo))
    assert BODY_A not in seen and BODY_B not in seen

    # Change near the end: the hunk has the END line but not BEGIN.
    edited2 = padded.copy()
    edited2[-3] = BODY_B
    (repo / "k.pem.py").write_text("\n".join(edited2), encoding="utf-8")
    git(repo, "add", "k.pem.py")
    seen = _seen(read_staged_change(repo))
    assert BODY_A not in seen and BODY_B not in seen and BODY_LAST not in seen


def test_credential_across_the_long_line_cut_is_masked(repo: Path, stage: Stage) -> None:
    stage({"a.py": "x = '" + "z" * 160 + " " + FAKE_KEY + "' + '" + "y" * 1200 + "'\n"})

    seen = _seen(read_staged_change(repo))

    assert FAKE_KEY not in seen
    assert FAKE_KEY[:30] not in seen
    # An AWS key is only recognised whole: cut before masking, it would show.
    aws = "AKIA" + "Q7ZP3XK9M2WB5TNH"
    (repo / "b.py").write_text("x = '" + "z" * 185 + " " + aws + "'\n", encoding="utf-8")
    git(repo, "add", "b.py")
    assert "AKIAQ7" not in _seen(read_staged_change(repo))


def test_secret_file_renamed_copied_or_deleted_leaks_nothing(repo: Path) -> None:
    content = f"TOKEN={FAKE_KEY}\nHOST=db\n" + _numbered(15)
    _commit(repo, {".env": content})
    git(repo, "mv", ".env", "settings.py")
    (repo / "settings.py").write_text(content + "more=1\n", encoding="utf-8")
    git(repo, "add", "settings.py")

    change = read_staged_change(repo)

    assert FAKE_KEY not in _seen(change)
    assert "HOST=db" not in _seen(change)
    assert _reasons(change)["settings.py"] is LeftOutReason.SECRET

    git(repo, "reset", "-q", "--hard")
    (repo / ".env").write_text(content + "edit=1\n", encoding="utf-8")
    (repo / "copy.py").write_text(content + "edit=1\n", encoding="utf-8")
    git(repo, "add", ".env", "copy.py")
    change = read_staged_change(repo)
    assert FAKE_KEY not in _seen(change)
    assert "HOST=db" not in _seen(change)

    git(repo, "reset", "-q", "--hard")
    git(repo, "rm", "-q", ".env")
    change = read_staged_change(repo)
    assert "HOST=db" not in _seen(change)
    assert _reasons(change)[".env"] is LeftOutReason.SECRET


def test_build_change_alone_leaves_out_a_rename_from_a_secret_file() -> None:
    file = FileDiff(
        path="settings.py",
        old_path=".env",
        hunks=(Hunk((DiffLine("added", 1, "x = 1"),)),),
        is_binary=False,
        is_submodule=False,
        is_deleted=False,
    )

    change = build_change([file])

    assert change.parts == []
    assert _reasons(change) == {"settings.py": LeftOutReason.SECRET}


def test_a_secret_value_in_a_comparison_is_masked(repo: Path, stage: Stage) -> None:
    secret = "Zq8" + "rT5vXw" * 4
    stage(
        {
            "t.py": (
                f'assert settings.api_key == "{secret}1"\n'
                f"assert settings.token != '{secret}2'\n"
                f'if (config.password === "{secret}3") {{}}\n'
                f'if (config.password !== "{secret}4") {{}}\n'
                f'assert "{secret}5" == settings.password\n'
                f"assert '{secret}6' != self.secret_key\n"
                'assert settings.password == "changeme"\n'
                'assert settings.name == "visible"\n'
            )
        }
    )

    seen = _seen(read_staged_change(repo))

    for n in range(1, 7):
        assert f"{secret}{n}" not in seen
    assert 'settings.password == "changeme"' in seen
    assert 'settings.name == "visible"' in seen


def test_more_assignment_forms_are_masked(repo: Path, stage: Stage) -> None:
    secret = "Zq8" + "rT5vXw" * 4
    stage(
        {
            "a.py": (
                f'config["password"] = "{secret}1"\n'
                f'os.environ["API_KEY"] = "{secret}2"\n'
                f'password := "{secret}3"\n'
                f"'password' => '{secret}4'\n"
                f'password = b"{secret}5"\n'
                f'password = f"{secret}6"\n'
                f"password = `{secret}7`\n"
                f'password: str = "{secret}8"\n'
            )
        }
    )

    seen = _seen(read_staged_change(repo))

    for n in range(1, 9):
        assert f"{secret}{n}" not in seen


def test_code_is_not_hidden_by_key_like_text(repo: Path, stage: Stage) -> None:
    prose = "this is some ordinary prose that is long enough to look odd"
    stage(
        {
            "scan.py": (
                'if "-----BEGIN ' + 'PRIVATE KEY-----" in text:\n'
                "    found = True\n"
                "    return scan(text)\n"
                "# " + prose + "\n"
                "# " + prose + "\n"
                "value = compute()\n"
            )
        }
    )

    seen = _seen(read_staged_change(repo))

    assert "found = True" in seen
    assert "return scan(text)" in seen
    assert "value = compute()" in seen
    assert prose in seen
    assert " in text:" in seen


def test_masking_is_linear_on_very_long_lines() -> None:
    import time

    from app.review.opinion.masking import mask_hunk

    size = 100_000
    shapes = [
        "a" * size,
        "0123456789abcdef" * (size // 16),
        "a." * (size // 2),
        '"' * size,
        "'" * size,
        '\\"' * (size // 2),
        "password=" * (size // 9),
        '"password": ' * (size // 12),
        "x = " + "AKIA" * (size // 4),
        "-----BEGIN " * (size // 11),
        "a" * 80 + "==" + '"' * size,
    ]
    for shape in shapes:
        for path in ("a.py", ".env.example"):
            started = time.perf_counter()
            mask_hunk(path, [DiffLine("added", 1, shape)])
            assert time.perf_counter() - started < 1.5, shape[:20]


# --- secrets passed as arguments, bearer tokens, more languages -------------


def test_a_secret_passed_as_the_string_after_its_name_is_masked(
    repo: Path, stage: Stage
) -> None:
    secret = "Zq8" + "rT5vXw" * 4
    stage(
        {
            "a.go": (
                f'os.Setenv("API_KEY", "{secret}1")\n'
                f'monkeypatch.setenv("API_KEY", "{secret}2")\n'
                f'os.getenv("API_KEY", "{secret}3")\n'
                f'environ.get("DB_PASSWORD",   "{secret}4")\n'
                f'os.Setenv("HOME", "{secret}5")\n'
                'os.Setenv("API_KEY", "changeme")\n'
            )
        }
    )

    seen = _seen(read_staged_change(repo))

    for n in range(1, 5):
        assert f"{secret}{n}" not in seen
    assert f"{secret}5" in seen  # a name that is not secret-like owns nothing
    assert 'os.Setenv("API_KEY", "changeme")' in seen


def test_an_opening_parenthesis_between_the_operator_and_the_string_is_allowed(
    repo: Path, stage: Stage
) -> None:
    secret = "Zq8" + "rT5vXw" * 4
    stage(
        {
            "a.py": (
                f'password = ("{secret}1")\n'
                f'token = ( b"{secret}2")\n'
                f'api_key: str = (("{secret}3"))\n'
                f'name = ("{secret}4")\n'
            )
        }
    )

    seen = _seen(read_staged_change(repo))

    for n in range(1, 4):
        assert f"{secret}{n}" not in seen
    assert f"{secret}4" in seen


def test_the_part_after_bearer_or_basic_is_masked_in_any_string(
    repo: Path, stage: Stage
) -> None:
    secret = "Zq8" + "rT5vXw" * 4
    stage(
        {
            "a.py": (
                f'headers = {{"Authorization": "Bearer {secret}1"}}\n'
                f"send('Basic {secret}2')\n"
                f'curl("-H", "Authorization: Bearer {secret}3")\n'
                'x = "Bearer short"\n'
                'y = "Bearer your_token_goes_here_please"\n'
                'z = "Bearer ${AUTH_TOKEN_FROM_ENVIRONMENT}"\n'
                f'pair = "Bearer {secret}4, Basic {secret}5"\n'
            )
        }
    )

    seen = _seen(read_staged_change(repo))

    for n in range(1, 6):
        assert f"{secret}{n}" not in seen
    assert "Bearer " in seen
    assert 'x = "Bearer short"' in seen
    assert "your_token_goes_here_please" in seen
    assert "${AUTH_TOKEN_FROM_ENVIRONMENT}" in seen


def test_other_languages_count_as_code_so_unquoted_expressions_stay_readable(
    repo: Path, stage: Stage
) -> None:
    secret = "Zq8" + "rT5vXw" * 4
    line = "password = read_password(reader)\n"
    names = ["a.go", "a.java", "a.cs", "a.rs", "a.rb", "a.php", "a.kt", "a.swift", "a.c", "a.cpp", "a.h"]
    stage({name: line + f'token = "{secret}"\n' for name in names})

    seen = _seen(read_staged_change(repo))

    assert "(21 chars)" not in seen  # nothing was masked as an unquoted value
    assert "read_password(reader)" in seen
    assert secret not in seen  # a quoted value is masked in code as before


def test_a_notes_file_still_masks_an_unquoted_value(repo: Path, stage: Stage) -> None:
    stage({"notes.txt": "password = read_password(reader)\n"})

    assert "read_password(reader)" not in _seen(read_staged_change(repo))


def test_the_new_masking_rules_are_linear_on_very_long_lines() -> None:
    import time

    from app.review.opinion.masking import mask_hunk

    size = 100_000
    shapes = [
        '"password", ' * (size // 12),
        '"a", ' * (size // 5),
        '"password",' + '"' * size,
        "Bearer " * (size // 7),
        '"Bearer ' + "a" * size,
        "'Basic '" * (size // 8),
        '= ("' * (size // 4),
        "password = (" * (size // 12) + '"x"',
        "(" * size + '"x"',
    ]
    for shape in shapes:
        for path in ("a.py", "a.go", ".env.example"):
            started = time.perf_counter()
            mask_hunk(path, [DiffLine("added", 1, shape)])
            assert time.perf_counter() - started < 1.5, shape[:20]


# --- protected folders -------------------------------------------------------


def test_files_in_protected_folders_are_left_out_with_a_reason_of_their_own(
    repo: Path, stage: Stage
) -> None:
    git(repo, "config", "core.excludesFile", "")
    stage(
        {
            ".rip/notes.py": "inside_rip = 1\n",
            ".local_openclaw/old.py": "inside_old = 1\n",
            "pkg/.RIP/deep.py": "inside_deep = 1\n",
            "kept.py": "visible = 1\n",
        }
    )

    change = read_staged_change(repo)
    seen = _seen(change)

    assert "inside_" not in seen
    assert "visible = 1" in seen
    reasons = _reasons(change)
    assert reasons[".rip/notes.py"] is LeftOutReason.PROTECTED
    assert reasons[".local_openclaw/old.py"] is LeftOutReason.PROTECTED
    assert reasons["pkg/.RIP/deep.py"] is LeftOutReason.PROTECTED
    assert "kept.py" not in reasons


def test_a_rename_out_of_a_protected_folder_is_left_out() -> None:
    file = FileDiff(
        path="moved.py",
        old_path=".rip/index/state.py",
        hunks=(Hunk((DiffLine("added", 1, "x = 1"),)),),
        is_binary=False,
        is_submodule=False,
        is_deleted=False,
    )

    change = build_change([file])

    assert change.parts == []
    assert _reasons(change) == {"moved.py": LeftOutReason.PROTECTED}


# --- labels ------------------------------------------------------------------


def test_a_fix_after_a_huge_file_gets_a_label_the_citation_pattern_can_read() -> None:
    from app.citations.claims import labels_in

    big = tuple(DiffLine("added", n, f"v{n} = {n}") for n in range(1, 15001))
    fix = Hunk(
        (
            DiffLine("context", 1, "a = 1"),
            DiffLine("removed", 2, "b = 1"),
            DiffLine("added", 2, "b = 2"),
        )
    )
    change = build_change(
        [
            FileDiff("a_big.py", None, (Hunk(big),), False, False, False, is_new=True),
            FileDiff("b_fix.py", None, (fix,), False, False, False),
        ]
    )

    labels = [label for label, item in change.excerpts.items() if item.path == "b_fix.py"]

    assert len(labels) == 1
    assert len(labels[0]) <= 4  # E plus at most three digits
    assert labels_in(f"- [{labels[0]}] Before: b was 1. Now it is 2.") == [labels[0]]
    assert all(len(label) <= 4 for label in change.excerpts)


def test_labels_count_up_in_the_order_the_excerpts_are_placed() -> None:
    lines = tuple(DiffLine("added", n, f"x{n} = {n}") for n in range(1, 61))
    change = build_change([FileDiff("a.py", None, (Hunk(lines),), False, False, False, is_new=True)])

    placed = [label for part in change.parts for label in part.labels]

    assert placed == [f"E{n}" for n in range(1, len(placed) + 1)]
    assert list(change.excerpts) == placed
    for part in change.parts:
        for label in part.labels:
            assert f"[{label}]" in part.text
