"""Weakening checks: skipped tests (T1), removed or vacuous assertions
(T2, T3, T4) and silenced errors (E1, E2).

All checks are pure functions over parsed diffs and look at code files only.
Generated files (by name or directory) are skipped whole. An added line over
1,000 characters is skipped on its own: it is neither checked nor counted as
an assertion added back, and every other line of the file is still checked.
"""

import re
from collections.abc import Iterator

from app.review.diff import DiffLine, FileDiff, Hunk
from app.review.models import Finding
from app.review.paths import classify_path, is_generated_path, is_long_line

_SKIP = re.compile(
    r"pytest\.mark\.skip\b|pytest\.skip\(|pytest\.mark\.xfail\b|pytest\.xfail\("
    r"|unittest\.skip\b|unittest\.expectedFailure\b"
    r"|\b(?:it|test|describe)\.(?:skip|only|todo|fails)\b"
    r"|\b(?:xit|xdescribe)\("
)

_ASSERTION = re.compile(
    r"(?:^|[\s;{(])(?:assert\b|expect\(|self\.assert\w*\(|pytest\.raises\()"
)

_CONSTANT_ASSERT = re.compile(
    r"^\s*assert\s+(?:True|[1-9]\d*)\s*(?:,|#|$)"
    r"|^\s*assert\s+(True|\d+)\s*==\s*\1\s*(?:,|#|$)"
    r"|\bexpect\(\s*(true|\d+)\s*\)\s*\.\s*(?:toBe|toEqual|toStrictEqual)\(\s*\2\s*\)"
    r"|\bexpect\(\s*true\s*\)\s*\.\s*toBeTruthy\(\)"
)

_PY_OPERATOR = re.compile(
    r"==|!=|<=|>=|<|>|\bis\s+not\b|\bis\b|\bnot\s+in\b|\bin\b"
)
_PY_LITERAL = re.compile(
    r"^(?:-?\d[\d_.]*|None|True|False|[bBrRfF]?\"[^\"]*\"|[bBrRfF]?'[^']*')$"
)
_UNITTEST_CALL = re.compile(r"\bself\.(assert\w*)\(")
_EXPECT_CALL = re.compile(r"\bexpect\(")
_FLIPPED = {"<": ">", ">": "<", "<=": ">=", ">=": "<="}

_E1 = re.compile(
    r"#\s*noqa\b(?!\s*:)"
    r"|#\s*type:\s*ignore\b(?!\s*\[)"
    r"|#\s*pyright:\s*ignore\b(?!\s*\[)"
    r"|(?://|/\*)\s*eslint-disable(?:-next-line|-line)?\s*(?:--.*?)?\s*(?:\*/)?\s*$"
    r"|@ts-(?:ignore|nocheck)\b",
    re.IGNORECASE,
)

_PY_HANDLER = re.compile(
    r"^(\s*)except(?:\s+(?:Exception|BaseException)(?:\s+as\s+\w+)?)?\s*:\s*(.*)$"
)
_JS_CATCH_OPEN = re.compile(r"\bcatch\s*(?:\([^)]*\))?\s*\{")
_JS_JSX_COMMENT = re.compile(r"\{\s*/\*.*?\*/\s*\}", re.DOTALL)
_JS_COMMENT = re.compile(r"/\*.*?\*/|//[^\n]*", re.DOTALL)
_NOOP_BODY = frozenset({"pass", "..."})
_WHITESPACE = re.compile(r"\s+")


def check_weakening(
    files: list[FileDiff], *, commit_changes_non_test_code: bool
) -> list[Finding]:
    findings: list[Finding] = []
    for file in files:
        kind = classify_path(file.path)
        if (
            not kind.is_code
            or kind.is_excluded
            or file.is_binary
            or file.is_submodule
            or is_generated_path(file.path)
        ):
            continue
        if file.is_deleted:
            if kind.is_test:
                findings.extend(_deleted_test_file(file))
            continue
        for hunk in file.hunks:
            for line in hunk.lines:
                if line.side == "added" and not is_long_line(line.text):
                    findings.extend(_line_findings(file.path, line))
            findings.extend(_e2(file.path, hunk))
            if kind.is_test:
                findings.extend(_t2(file.path, hunk))
                if commit_changes_non_test_code:
                    findings.extend(_t4(file.path, hunk))
    return findings


def _line_findings(path: str, line: DiffLine) -> Iterator[Finding]:
    text = line.text
    if _SKIP.search(text):
        yield Finding("RIP-T1", path, line.number, "added", "test skipped or switched off")
    if _CONSTANT_ASSERT.search(text):
        yield Finding("RIP-T3", path, line.number, "added", "assertion that cannot fail")
    if _E1.search(text):
        yield Finding(
            "RIP-E1", path, line.number, "added", "error check silenced without naming a rule"
        )


def _is_assertion(text: str) -> bool:
    return bool(_ASSERTION.search(text)) and not text.lstrip().startswith(("#", "//"))


def _is_added_assertion(line: DiffLine) -> bool:
    return (
        line.side == "added"
        and not is_long_line(line.text)
        and _is_assertion(line.text)
    )


def _deleted_test_file(file: FileDiff) -> list[Finding]:
    count = sum(
        1
        for hunk in file.hunks
        for line in hunk.lines
        if line.side == "removed" and _is_assertion(line.text)
    )
    if not count:
        return []
    return [
        Finding(
            "RIP-T2", file.path, 1, "removed", f"test file deleted; {count} assertions removed"
        )
    ]


def _t2(path: str, hunk: Hunk) -> list[Finding]:
    removed = [ln for ln in hunk.lines if ln.side == "removed" and _is_assertion(ln.text)]
    if not removed:
        return []
    if any(_is_added_assertion(ln) for ln in hunk.lines):
        return []
    noun = "assertion" if len(removed) == 1 else "assertions"
    return [
        Finding(
            "RIP-T2",
            path,
            removed[0].number,
            "removed",
            f"{len(removed)} {noun} removed with none added back",
        )
    ]


def _squash(text: str) -> str:
    return _WHITESPACE.sub("", text)


def _mask(text: str) -> str:
    """Blank out quoted text and anything inside brackets, keeping the length."""

    out: list[str] = []
    quote = ""
    depth = 0
    for ch in text:
        if quote:
            out.append("_")
            if ch == quote:
                quote = ""
        elif ch in "\"'`":
            quote = ch
            out.append("_")
        elif ch in "([{":
            depth += 1
            out.append("_")
        elif ch in ")]}":
            depth = max(0, depth - 1)
            out.append("_")
        else:
            out.append("_" if depth else ch)
    return "".join(out)


def _split_top_level_commas(text: str) -> list[str]:
    masked = _mask(text)
    parts: list[str] = []
    start = 0
    for pos, ch in enumerate(masked):
        if ch == ",":
            parts.append(text[start:pos])
            start = pos + 1
    parts.append(text[start:])
    return parts


def _parse_python_assert(text: str) -> tuple[str, str] | None:
    body = text.lstrip()[len("assert") :]
    masked = _mask(body)
    hash_at = masked.find("#")
    if hash_at != -1:
        body, masked = body[:hash_at], masked[:hash_at]
    comma_at = masked.find(",")
    if comma_at != -1:
        body, masked = body[:comma_at], masked[:comma_at]
    match = _PY_OPERATOR.search(masked)
    if match is None:
        return _squash(body), ""
    left = body[: match.start()].strip()
    right = body[match.end() :].strip()
    operator = _squash(match.group())
    if _PY_LITERAL.match(left) and not _PY_LITERAL.match(right):
        left, right = right, left
        operator = _FLIPPED.get(operator, operator)
    return _squash(left), operator + _squash(right)


def _parse_unittest_assert(text: str, match: re.Match[str]) -> tuple[str, str] | None:
    end = text.rfind(")")
    if end <= match.end():
        return None
    args = _split_top_level_commas(text[match.end() : end])
    subject = _squash(args[0])
    expected = _squash(args[1]) if len(args) > 1 else ""
    return subject, f"{match.group(1)}|{expected}"


def _parse_expect(text: str, match: re.Match[str]) -> tuple[str, str] | None:
    """`expect(X).matcher(Y)`. Multi-line expect( calls are not supported."""

    depth = 1
    quote = ""
    for pos in range(match.end(), len(text)):
        ch = text[pos]
        if quote:
            if ch == quote:
                quote = ""
        elif ch in "\"'`":
            quote = ch
        elif ch in "([{":
            depth += 1
        elif ch in ")]}":
            depth -= 1
            if depth == 0:
                rest = text[pos + 1 :].strip().rstrip(";")
                return _squash(text[match.end() : pos]), _squash(rest)
    return None


def _parse_assertion(text: str) -> tuple[str, str] | None:
    """Split an assertion into (subject, operator plus expected value)."""

    unittest = _UNITTEST_CALL.search(text)
    if unittest:
        return _parse_unittest_assert(text, unittest)
    expect = _EXPECT_CALL.search(text)
    if expect:
        return _parse_expect(text, expect)
    if text.lstrip().startswith("assert"):
        return _parse_python_assert(text)
    return None


def _t4(path: str, hunk: Hunk) -> list[Finding]:
    removed: dict[str, set[str]] = {}
    for ln in hunk.lines:
        if ln.side == "removed" and _is_assertion(ln.text):
            parsed = _parse_assertion(ln.text)
            if parsed and parsed[0]:
                removed.setdefault(parsed[0], set()).add(parsed[1])
    findings: list[Finding] = []
    for ln in hunk.lines:
        if not _is_added_assertion(ln):
            continue
        parsed = _parse_assertion(ln.text)
        if parsed is None or parsed[0] not in removed or parsed[1] in removed[parsed[0]]:
            continue
        findings.append(
            Finding(
                "RIP-T4",
                path,
                ln.number,
                "added",
                "expected value changed alongside non-test code; "
                "confirm the new expectation is right",
                informational=True,
            )
        )
    return findings


def _indent(text: str) -> int:
    expanded = text.expandtabs()
    return len(expanded) - len(expanded.lstrip())


def _e2(path: str, hunk: Hunk) -> Iterator[Finding]:
    lines = [ln for ln in hunk.lines if ln.side != "removed"]
    for index, line in enumerate(lines):
        if line.side != "added" or is_long_line(line.text):
            continue
        if _swallows_py(lines, index) or _swallows_js(lines, index):
            yield Finding(
                "RIP-E2", path, line.number, "added", "broad error handler swallows the error"
            )


def _swallows_py(lines: list[DiffLine], index: int) -> bool:
    match = _PY_HANDLER.match(lines[index].text.expandtabs())
    if match is None:
        return False
    inline = match.group(2).split("#")[0].strip()
    if inline:
        return inline in _NOOP_BODY
    base = len(match.group(1))
    body: list[str] = []
    for line in lines[index + 1 :]:
        stripped = line.text.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if _indent(line.text) <= base:
            break
        body.append(stripped)
    return bool(body) and all(s in _NOOP_BODY for s in body)


def _swallows_js(lines: list[DiffLine], index: int) -> bool:
    """A catch whose body is empty or holds only comments."""

    match = _JS_CATCH_OPEN.search(lines[index].text)
    if match is None:
        return False
    rest = lines[index].text[match.end() :] + "\n"
    rest += "\n".join(line.text for line in lines[index + 1 :])
    rest = _JS_COMMENT.sub("", _JS_JSX_COMMENT.sub("", rest))
    return rest.lstrip().startswith("}")
