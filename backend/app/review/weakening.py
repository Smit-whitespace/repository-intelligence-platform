"""Weakening checks: skipped tests (T1), removed or vacuous assertions
(T2, T3, T4) and silenced errors (E1, E2).

All checks are pure functions over parsed diffs and look at code files only.
"""

import re
from collections.abc import Iterator

from app.review.diff import DiffLine, FileDiff, Hunk
from app.review.models import Finding
from app.review.paths import classify_path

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

_SUBJECT_PY = re.compile(
    r"^\s*assert\s+(.*?)\s*(?:==|!=|<=|>=|<|>|\bis\s+not\b|\bis\b|\bnot\s+in\b|\bin\b|,|#|$)"
)
_SUBJECT_JS = re.compile(r"\bexpect\((.*?)\)\s*\.")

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
_JS_EMPTY_CATCH = re.compile(r"\bcatch\s*(?:\([^)]*\))?\s*\{\s*\}")
_JS_OPEN_CATCH = re.compile(r"\bcatch\s*(?:\([^)]*\))?\s*\{\s*$")
_NOOP_BODY = frozenset({"pass", "..."})
_WHITESPACE = re.compile(r"\s+")


def check_weakening(
    files: list[FileDiff], *, commit_changes_non_test_code: bool
) -> list[Finding]:
    findings: list[Finding] = []
    for file in files:
        kind = classify_path(file.path)
        if not kind.is_code or kind.is_excluded or file.is_binary or file.is_submodule:
            continue
        if file.is_deleted:
            if kind.is_test:
                findings.extend(_deleted_test_file(file))
            continue
        for hunk in file.hunks:
            for line in hunk.lines:
                if line.side == "added":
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
    if any(ln.side == "added" and _is_assertion(ln.text) for ln in hunk.lines):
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


def _subject(text: str) -> str | None:
    match = _SUBJECT_JS.search(text) or _SUBJECT_PY.search(text)
    return None if match is None else _squash(match.group(1))


def _t4(path: str, hunk: Hunk) -> list[Finding]:
    removed: dict[str, str] = {}
    for ln in hunk.lines:
        if ln.side == "removed" and _is_assertion(ln.text):
            subject = _subject(ln.text)
            if subject:
                removed[subject] = _squash(ln.text)
    findings: list[Finding] = []
    for ln in hunk.lines:
        if ln.side != "added" or not _is_assertion(ln.text):
            continue
        subject = _subject(ln.text)
        old = removed.get(subject) if subject else None
        if old is not None and old != _squash(ln.text):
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
        if line.side != "added":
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
    text = lines[index].text
    if _JS_EMPTY_CATCH.search(text):
        return True
    if not _JS_OPEN_CATCH.search(text):
        return False
    for line in lines[index + 1 :]:
        stripped = line.text.strip()
        if not stripped or stripped.startswith("//"):
            continue
        return stripped.startswith("}")
    return False
