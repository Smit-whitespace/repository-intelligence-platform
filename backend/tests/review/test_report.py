import json
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path

from app.review.engine import review_staged
from app.review.models import Finding
from app.review.report import (
    ReviewedFinding,
    ReviewReport,
    printable,
    render_json,
    render_text,
)

SECRET = "s3cr3t-Pa55-" + "real"
NOTE = "rip: " + "accepted"


def _report(*, blocking: bool = True) -> ReviewReport:
    skip = Finding("RIP-T1", "a.test.js", 3, "added", f"Test skipped ({NOTE} in message)")
    open_ = Finding("RIP-S1", "tests/t.py", 4, "added", "test holds a value")
    gone = Finding("RIP-T2", "tests/t.py", 9, "removed", "1 assertion removed")
    return ReviewReport(
        findings=(
            ReviewedFinding(open_, False, False, None, blocking),
            ReviewedFinding(skip, True, True, f"{NOTE} RIP-T1 flaky on runner", blocking),
            ReviewedFinding(gone, True, True, "moved elsewhere ok", blocking),
        ),
        checked_files=3,
        changed_lines=20,
        not_checked={".go": 1, ".rs": 1},
        notes=2,
        seconds=0.08,
        blocking_requested=blocking,
    )


def test_text_never_contains_acceptance_syntax() -> None:
    report = _report()

    assert NOTE not in render_text(report)
    assert NOTE not in render_json(report)


def test_text_lists_self_accepted_section_and_footer() -> None:
    text = render_text(_report())

    assert "Self-accepted in this commit" in text
    assert "Checked for keys only: 2 files (.go, .rs)" in text
    assert "These checks catch common forms only" in text
    assert "(removed)" in text
    assert "3 findings" in text and "2 self-accepted" in text


def test_warn_mode_line_only_when_blocking_not_requested() -> None:
    assert "Warn mode" in render_text(_report(blocking=False))
    assert "Warn mode" not in render_text(_report(blocking=True))


def test_json_shape() -> None:
    data = json.loads(render_json(_report()))

    assert set(data["findings"][0]) == {
        "check_id",
        "path",
        "line",
        "side",
        "message",
        "informational",
        "accepted",
        "self_accepted",
        "reason",
        "blocks",
    }
    assert data["not_checked"] == {".go": 1, ".rs": 1}
    assert data["exit_code"] == 1


def test_no_unmasked_secret_in_any_output(repo: Path, stage: Callable) -> None:
    stage(
        {
            ".env.example": f"# API_KEY={SECRET}\n",
            "tests/test_cfg.py": f'def test_c():\n    assert load() == "{SECRET}"\n',
        }
    )

    report = review_staged(repo, block=True, accept_reviewed=False)

    assert report.findings
    assert SECRET not in render_text(report)
    assert SECRET not in render_json(report)


def test_generated_files_listed_by_path_and_long_lines_counted() -> None:
    report = replace(
        _report(),
        not_checked={},
        generated=("web/app.min.js", "dist/bundle.js"),
        long_lines=(("web/hand.js", 3), ("app/mod.py", 7)),
    )

    text = render_text(report)
    data = json.loads(render_json(report))

    assert "Checked for keys only (generated or minified): web/app.min.js, dist/bundle.js" in text
    assert "no other rules for these files" not in text
    assert "Checked for keys only (line over 1,000 characters): web/hand.js:3, app/mod.py:7" in text
    assert data["generated"] == ["web/app.min.js", "dist/bundle.js"]
    assert data["long_lines_skipped"] == 2
    assert data["long_lines"] == [
        {"path": "web/hand.js", "line": 3},
        {"path": "app/mod.py", "line": 7},
    ]


def test_minified_file_named_in_real_review(repo: Path, stage: Callable) -> None:
    stage({"web/app.min.js": "function f(){try{x()}catch{}}\n", "main.go": "package x\n"})

    text = render_text(review_staged(repo, block=False, accept_reviewed=False))

    assert "Checked for keys only (generated or minified): web/app.min.js" in text
    assert "Checked for keys only: 1 files (.go)" in text


def test_control_characters_in_paths_are_escaped() -> None:
    path = "a\nRIP-T1  forged.py:1  fake row\x1b[2K‮yp.txt"
    finding = Finding("RIP-T1", path, 3, "added", "message\x1b[1A x")
    report = ReviewReport(
        findings=(ReviewedFinding(finding, False, False, None, False),),
        checked_files=1,
        changed_lines=1,
        not_checked={".x\x07": 1},
        notes=0,
        seconds=0.0,
        generated=("dist/\x1b]0;t\x07.js",),
    )

    text = render_text(report)

    assert "\x1b" not in text and "‮" not in text and "\x07" not in text
    assert " " not in text
    assert "a\\x0aRIP-T1  forged.py:1  fake row\\x1b[2K\\u{202e}yp.txt:3" in text
    assert "message\\x1b[1A\\u{2028}x" in text
    assert "dist/\\x1b]0;t\\x07.js" in text
    rows = [line for line in text.splitlines() if line.startswith("RIP-")]
    assert len(rows) == 1

    raw = render_json(report)
    assert "\x1b" not in raw and "‮" not in raw and " " not in raw
    assert json.loads(raw)["findings"][0]["path"] == path


def test_printable_leaves_ordinary_text_alone() -> None:
    assert printable("tests/tëst_ü.py — ok\\x") == "tests/tëst_ü.py — ok\\x"
    assert printable("\t\x7f\x85​") == "\\x09\\x7f\\x85\\u{200b}"


def test_padded_long_lines_listed_by_location_without_content(
    repo: Path, stage: Callable
) -> None:
    pad = "z" * 1100
    skip_line = f"it.skip('later', () => {{}}); // {pad}"
    handler = f"try {{ go(); }} catch (e) {{}} // {pad}"
    stage(
        {
            "web/a.test.js": "const x = 1;\n" + skip_line + "\n",
            "web/b.js": "let y = 2;\n" + handler + "\n",
            "app/c.py": f"try:\n    go()\nexcept Exception: pass  # {pad}\n",
        }
    )

    report = review_staged(repo, block=True, accept_reviewed=False)
    text = render_text(report)
    raw = render_json(report)

    assert report.findings == ()
    for where in ("web/a.test.js:2", "web/b.js:2", "app/c.py:3"):
        assert where in text
    assert "Checked for keys only (line over 1,000 characters):" in text
    assert {(i["path"], i["line"]) for i in json.loads(raw)["long_lines"]} == {
        ("web/a.test.js", 2),
        ("web/b.js", 2),
        ("app/c.py", 3),
    }
    for output in (text, raw):
        assert pad not in output
        assert "it.skip" not in output
        assert "except Exception" not in output


def test_long_line_paths_are_escaped() -> None:
    report = replace(_report(), long_lines=(("x\n\x1b[2Kforged.py", 4),))

    text = render_text(report)

    assert "x\\x0a\\x1b[2Kforged.py:4" in text
    assert "\x1b" not in text


def test_render_json_ends_with_one_new_line() -> None:
    plain = render_json(_report())
    extra = render_json(_report(), {"opinion": None})

    assert plain.endswith("}\n") and not plain.endswith("\n\n")
    assert extra.endswith("}\n") and not extra.endswith("\n\n")


def test_checks_that_did_not_run_are_shown_after_the_findings_and_in_json() -> None:
    from dataclasses import replace

    from app.review.report import NotRun

    report = replace(
        _report(), not_run=(NotRun("example files", "ValueError"), NotRun("file\x1b[2K", "x"))
    )

    text = render_text(report)

    assert "Did not run: example files (ValueError)\n" in text
    assert text.index("RIP-") < text.index("Did not run: example files")
    assert "\x1b" not in text
    assert json.loads(render_json(report))["not_run"][0] == {
        "check": "example files",
        "reason": "ValueError",
    }
    assert json.loads(render_json(_report()))["not_run"] == []


def test_exit_code_when_a_check_did_not_run() -> None:
    from app.review.report import NotRun

    not_run = (NotRun("file counts", "ValueError"),)
    report = ReviewReport(
        findings=(), checked_files=0, changed_lines=0, not_checked={}, notes=0, seconds=0.0,
        not_run=not_run,
    )

    assert report.exit_code == 2
    assert "nothing was blocked" not in render_text(report)
