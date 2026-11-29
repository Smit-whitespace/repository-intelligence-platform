from collections.abc import Sequence

import pytest

from app.review.diff import FileDiff, parse_diff
from app.review.weakening import check_weakening

TEST_PY = "backend/tests/unit/test_x.py"
TEST_TS = "frontend/src/api.test.ts"


def diff_of(
    path: str, added: Sequence[str] = (), removed: Sequence[str] = ()
) -> list[FileDiff]:
    body = "".join(f"-{r}\n" for r in removed) + "".join(f"+{a}\n" for a in added)
    text = (
        f"diff --git a/{path} b/{path}\nindex 1..2 100644\n"
        f"--- a/{path}\n+++ b/{path}\n"
        f"@@ -1,{len(removed)} +1,{len(added)} @@\n{body}"
    )
    return parse_diff(text)


def ids(files: list[FileDiff], changes_code: bool = False) -> list[str]:
    return [f.check_id for f in check_weakening(files, commit_changes_non_test_code=changes_code)]


@pytest.mark.parametrize(
    "line",
    [
        "@pytest.mark.skip",
        '    pytest.skip("x")',
        "@unittest.expectedFailure",
        "  it.skip('a', () => {})",
        "  it.todo('a')",
        "  it.fails('a', () => {})",
        "describe.only('a', () => {})",
    ],
)
def test_t1_fires(line: str) -> None:
    assert ids(diff_of(TEST_PY, added=[line])) == ["RIP-T1"]


def test_t1_quiet_on_conditional_skip() -> None:
    line = '@pytest.mark.skipif(sys.platform == "win32", reason="x")'
    assert ids(diff_of(TEST_PY, added=[line])) == []


def test_t1_quiet_on_non_code_file() -> None:
    assert ids(diff_of("docs/notes.md", added=["it.skip("])) == []


def test_t2_one_finding_per_hunk_with_count() -> None:
    files = diff_of(TEST_PY, removed=["    assert a", "    assert b", "    assert c"])
    [finding] = check_weakening(files, commit_changes_non_test_code=False)
    assert finding.check_id == "RIP-T2"
    assert "3" in finding.message
    assert finding.side == "removed"
    assert finding.line == 1


def test_t2_commented_out_assertion() -> None:
    files = diff_of(TEST_PY, removed=["    assert x == 1"], added=["    # assert x == 1"])
    assert ids(files) == ["RIP-T2"]


def test_t2_quiet_when_assertion_added_back() -> None:
    files = diff_of(TEST_PY, removed=["    assert x == 1"], added=["    assert x == 1"])
    assert ids(files) == []


def test_t2_quiet_outside_test_files() -> None:
    assert ids(diff_of("backend/app/x.py", removed=["    assert x"])) == []


def test_t2_deleted_test_file_is_one_finding() -> None:
    removed = "".join(f"-    assert v{i}\n" for i in range(40))
    text = (
        f"diff --git a/{TEST_PY} b/{TEST_PY}\ndeleted file mode 100644\nindex 1..0\n"
        f"--- a/{TEST_PY}\n+++ /dev/null\n@@ -1,40 +0,0 @@\n{removed}"
    )
    [finding] = check_weakening(parse_diff(text), commit_changes_non_test_code=False)
    assert finding.check_id == "RIP-T2"
    assert finding.line == 1
    assert finding.side == "removed"


@pytest.mark.parametrize(
    "line", ["    assert True", "    assert 1", "expect(true).toBe(true)", "expect(1).toBe(1)"]
)
def test_t3_fires(line: str) -> None:
    assert ids(diff_of("backend/app/x.py", added=[line])) == ["RIP-T3"]


def test_t3_quiet_on_real_assert() -> None:
    assert ids(diff_of(TEST_PY, added=["    assert result is True"])) == []


def test_t4_python_value_changed() -> None:
    files = diff_of(TEST_PY, removed=["    assert total == 42"], added=["    assert total == 41"])
    [finding] = check_weakening(files, commit_changes_non_test_code=True)
    assert finding.check_id == "RIP-T4"
    assert finding.informational
    assert finding.side == "added"


def test_t4_weaker_matcher() -> None:
    files = diff_of(TEST_TS, removed=["  expect(x).toBe(5)"], added=["  expect(x).toBeDefined()"])
    assert ids(files, changes_code=True) == ["RIP-T4"]


def test_t4_quiet_without_code_change() -> None:
    files = diff_of(TEST_PY, removed=["    assert total == 42"], added=["    assert total == 41"])
    assert ids(files, changes_code=False) == []


def test_t4_quiet_for_different_subject() -> None:
    files = diff_of(TEST_PY, removed=["    assert a == 1"], added=["    assert b == 2"])
    assert ids(files, changes_code=True) == []


@pytest.mark.parametrize(
    "line",
    [
        "x = 1  # noqa",
        "x = 1  #noqa",
        "x = f()  # type: ignore",
        "x = f()  #type:ignore",
        "// eslint-disable-next-line",
        "// @ts-ignore",
        "// @ts-nocheck",
    ],
)
def test_e1_fires(line: str) -> None:
    assert ids(diff_of("backend/app/x.py", added=[line])) == ["RIP-E1"]


@pytest.mark.parametrize(
    "line",
    [
        "x = 1  # noqa: SLF001",
        "x = f()  # type: ignore[attr-defined]",
        "// eslint-disable-next-line no-console",
        "// @ts-expect-error",
    ],
)
def test_e1_quiet(line: str) -> None:
    assert ids(diff_of("backend/app/x.py", added=[line])) == []


@pytest.mark.parametrize(
    "lines",
    [
        ["try:", "    f()", "except:", "    pass"],
        ["try:", "    f()", "except Exception:", "    ..."],
    ],
)
def test_e2_python_fires(lines: list[str]) -> None:
    assert ids(diff_of("backend/app/x.py", added=lines)) == ["RIP-E2"]


@pytest.mark.parametrize("line", ["catch (e) {}", "} catch {}"])
def test_e2_js_fires(line: str) -> None:
    assert ids(diff_of("frontend/src/a.ts", added=[line])) == ["RIP-E2"]


def test_e2_multiline_js_fires() -> None:
    assert ids(diff_of("frontend/src/a.ts", added=["} catch (e) {", "}"])) == ["RIP-E2"]


def test_e2_quiet_on_narrow_handler() -> None:
    lines = ["try:", "    f()", "except FileNotFoundError:", "    pass"]
    assert ids(diff_of("backend/app/x.py", added=lines)) == []


def test_e2_quiet_when_handled() -> None:
    lines = ["try:", "    f()", "except Exception as exc:", "    log(exc)"]
    assert ids(diff_of("backend/app/x.py", added=lines)) == []


def test_excluded_paths_skipped() -> None:
    assert ids(diff_of("backend/tests/review/test_a.py", added=["x = 1  # noqa"])) == []


@pytest.mark.parametrize(
    "lines",
    [
        ["} catch (e) { /* ignore */ }"],
        ["} catch (e) { // ignore", "}"],
        ["} catch (e) {", "  /* ignore", "     this */", "}"],
        ["} catch {", "  // nothing", "}"],
    ],
)
def test_e2_comment_only_js_body_fires(lines: list[str]) -> None:
    assert ids(diff_of("frontend/src/a.ts", added=lines)) == ["RIP-E2"]


def test_e2_js_body_with_statement_is_quiet() -> None:
    lines = ["} catch (e) {", "  // report it", "  report(e);", "}"]
    assert ids(diff_of("frontend/src/a.ts", added=lines)) == []


def test_e2_python_pass_with_comment_fires() -> None:
    lines = ["try:", "    f()", "except Exception:", "    # ignore", "    pass"]
    assert ids(diff_of("backend/app/x.py", added=lines)) == ["RIP-E2"]


def t4(path: str, removed: str, added: str) -> list[str]:
    return ids(diff_of(path, removed=[removed], added=[added]), changes_code=True)


def test_t4_quiet_for_different_call_arguments() -> None:
    assert t4(TEST_PY, "    assert f(a, b) == 1", "    assert f(a, c) == 1") == []


def test_t4_quiet_when_only_message_added() -> None:
    assert t4(TEST_PY, "    assert x == 1", '    assert x == 1, "msg"') == []


def test_t4_quiet_when_only_comment_added() -> None:
    assert t4(TEST_PY, "    assert x == 1", "    assert x == 1  # why") == []


def test_t4_fires_on_unittest_expected_change() -> None:
    assert t4(TEST_PY, "    self.assertEqual(x, 1)", "    self.assertEqual(x, 2)") == ["RIP-T4"]


def test_t4_fires_when_literal_is_on_the_left() -> None:
    assert t4(TEST_PY, "    assert 42 == total", "    assert total == 41") == ["RIP-T4"]


def test_t4_quiet_when_literal_swapped_sides_only() -> None:
    assert t4(TEST_PY, "    assert 42 == total", "    assert total == 42") == []


def test_t4_fires_on_operator_change_with_message() -> None:
    assert t4(TEST_PY, "    assert x == 1", '    assert x is not None, "set"') == ["RIP-T4"]
