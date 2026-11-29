from collections.abc import Sequence

from app.review.diff import FileDiff, parse_diff
from app.review.git import StagedPath
from app.review.secrets import (
    check_example_values,
    check_secret_files,
    check_test_secrets,
)

SK = "sk-" + "a" * 48
GHP = "ghp_" + "b" * 36


def diff_of(
    path: str,
    added: Sequence[str] = (),
    removed: Sequence[str] = (),
) -> list[FileDiff]:
    body = "".join(f"-{r}\n" for r in removed) + "".join(f"+{a}\n" for a in added)
    text = (
        f"diff --git a/{path} b/{path}\nindex 1..2 100644\n"
        f"--- a/{path}\n+++ b/{path}\n"
        f"@@ -1,{len(removed)} +1,{len(added)} @@\n{body}"
    )
    return parse_diff(text)


def staged(path: str, status: str = "A") -> StagedPath:
    return StagedPath(path=path, status=status, old_path=None)


def test_s3_secret_file_blocks_and_cannot_be_accepted() -> None:
    [finding] = check_secret_files([staged(".env"), staged(".env.example")])
    assert finding.check_id == "RIP-S3"
    assert finding.always_blocks
    assert not finding.can_accept
    assert finding.side == "file"


def test_s3_ignores_deleted_secret_file() -> None:
    assert check_secret_files([staged(".env", "D")]) == []


def test_s2_commented_real_value_in_example() -> None:
    files = diff_of(".env.example", added=[f"# OPENAI_API_KEY={SK}"])
    [finding] = check_example_values(files)
    assert finding.check_id == "RIP-S2"
    assert finding.line == 1
    quiet = diff_of(".env.example", added=["API_KEY=your-key-here"])
    assert check_example_values(quiet) == []
    [dist] = check_example_values(
        diff_of(".env.dist", added=["DB_PASSWORD=s3cr3t-Pa55"]),
    )
    assert dist.check_id == "RIP-S2"


def test_s2_credential_shape_under_ordinary_name() -> None:
    assert check_example_values(diff_of("a.example", added=[f"URL={GHP}"]))


def test_s1_credential_shape_in_test() -> None:
    files = diff_of("tests/test_x.py", added=[f'    assert token == "{GHP}"'])
    [finding] = check_test_secrets(files, {})
    assert finding.check_id == "RIP-S1"
    assert finding.path == "tests/test_x.py"


def test_s1_value_from_example_file() -> None:
    values = {"s3cr3t-Pa55": ".env.example"}
    line = 'login("s3cr3t-Pa55")'
    [finding] = check_test_secrets(diff_of("tests/test_x.py", added=[line]), values)
    assert ".env.example" in finding.message
    assert check_test_secrets(diff_of("app/x.py", added=[line]), values) == []


def test_s1_ordinary_test_values_quiet() -> None:
    lines = ['expect(x).toBe("the-token")', 'h = "Bearer secret"', 't = "sk-test"']
    assert check_test_secrets(diff_of("web/a.test.ts", added=lines), {}) == []


def test_excluded_paths_skipped() -> None:
    files = diff_of("backend/tests/review/test_y.py", added=[f'"{SK}"'])
    assert check_test_secrets(files, {}) == []


def test_messages_mask_values() -> None:
    findings = [
        *check_test_secrets(diff_of("tests/test_x.py", added=[f'"{SK}"']), {}),
        *check_example_values(diff_of(".env.sample", added=[f"API_KEY={SK}"])),
        *check_test_secrets(
            diff_of("tests/test_x.py", added=['"s3cr3t-Pa55"']),
            {"s3cr3t-Pa55": ".env.example"},
        ),
    ]
    assert len(findings) == 3
    for finding in findings:
        assert SK not in finding.message
        assert "s3cr3t-Pa55" not in finding.message


def _s2(line: str) -> list[object]:
    return list(check_example_values(diff_of(".env.example", added=[line])))


def test_s2_prose_comments_quiet() -> None:
    assert _s2("# password: required") == []
    assert _s2("# SECRET_KEY: generate with openssl rand -hex 32") == []


def test_s2_comment_variants_fire() -> None:
    for line in (
        f"## KEY={SK}",
        f"// KEY={SK}",
        f"; KEY={SK}",
        f"# real key {SK}",
        "# DB_PASSWORD=real-9f3k2x",
    ):
        assert len(_s2(line)) == 1, line


def test_s2_inline_comment_does_not_hide_value() -> None:
    assert len(_s2("DB_PASSWORD=s3cr3t-Pa55 # your-key-here")) == 1
    assert len(_s2("API_KEY=real-9f3k2x # fake")) == 1
    assert _s2("API_KEY=your-key-here # real-9f3k2x") == []
