"""RIP-S4: keys of a known shape in ordinary files.

Every fake key is built at run time, so none is written whole here.
"""

import json
import time
from collections.abc import Callable
from pathlib import Path

import pytest

from app.review.diff import DiffLine, FileDiff, Hunk
from app.review.engine import review_staged
from app.review.keys import check_ordinary_keys
from app.review.opinion.masking import mask_hunk
from app.review.values import credential_spans, credential_tokens, has_credential_shape
from app.review.report import ReviewedFinding, ReviewReport, render_json, render_text, safe_text

from .conftest import git, make_rip

BODY = "a1B2" * 12
HEADER = "-----BEGIN " + "PRIVATE KEY-----"
NEW_KEYS = {
    "google": "AIza" + ("a1B2" * 9)[:35],
    "stripe": "sk_" + "live_" + BODY,
    "stripe-restricted": "rk_" + "live_" + BODY,
    "gitlab": "glpat-" + BODY,
}
KEYS = {
    **NEW_KEYS,
    "aws": "AKIA" + "A1B2" * 4,
    "github": "ghp_" + BODY,
    "github-fine-grained": "github_pat_" + BODY,
    "openai": "sk-" + BODY,
    "slack": "xoxb-" + BODY,
    "private-key": HEADER + "\\n" + BODY,
    "jwt": "eyJ" + BODY + "." + BODY + "." + BODY,
}
OPENAI = KEYS["openai"]
NOTE = "rip: " + "accepted"
REPO_ROOT = Path(__file__).resolve().parents[3]


def _review(repo: Path, *, block: bool = False, accept: bool = False) -> ReviewReport:
    return review_staged(repo, block=block, accept_reviewed=accept)


def _s4(report: ReviewReport) -> list[ReviewedFinding]:
    return [item for item in report.findings if item.finding.check_id == "RIP-S4"]


def _added(path: str, *texts: str) -> FileDiff:
    lines = tuple(DiffLine("added", i, text) for i, text in enumerate(texts, start=1))
    return FileDiff(path, None, (Hunk(lines),), False, False, False)


def _found(*texts: str, path: str = "src/a.py") -> list[int | None]:
    return [finding.line for finding in check_ordinary_keys([_added(path, *texts)])]


@pytest.mark.parametrize("key", KEYS.values(), ids=KEYS.keys())
def test_every_shape_is_found_in_code_yaml_and_json(
    repo: Path, stage: Callable, key: str
) -> None:
    stage(
        {
            "config.py": f'import os\nKEY = "{key}"\n',
            "config/app.yaml": f"name: app\nkey: {key}\n",
            "settings.json": f'{{\n  "key": "{key}"\n}}\n',
        }
    )

    report = _review(repo)

    assert [(i.finding.path, i.finding.line) for i in _s4(report)] == [
        ("config.py", 2),
        ("config/app.yaml", 2),
        ("settings.json", 2),
    ]
    assert not report.not_run
    for output in (render_text(report), render_json(report)):
        assert key not in output
        assert BODY not in output


@pytest.mark.parametrize("key", NEW_KEYS.values(), ids=NEW_KEYS.keys())
def test_the_new_shapes_reach_the_other_checks_and_masking(
    repo: Path, stage: Callable, key: str
) -> None:
    stage({"tests/test_a.py": f'KEY = "{key}"\n', ".env.example": f"NOTE={key}\n"})

    report = _review(repo)

    assert {(i.finding.check_id, i.finding.path) for i in report.findings} == {
        ("RIP-S1", "tests/test_a.py"),
        ("RIP-S2", ".env.example"),
    }
    assert key not in safe_text(f"before {key} after")
    [line] = mask_hunk("app.go", [DiffLine("added", 1, f"call({key})")])
    assert key not in line.text


def test_the_message_says_what_to_do_and_masks_the_key() -> None:
    [finding] = check_ordinary_keys([_added("a.py", OPENAI)])

    assert finding.message == (
        "looks like a real key or token: sk-a…(51 chars). "
        "Move it to an environment variable. "
        "If it was ever pushed, replace the key."
    )


def test_only_a_google_key_mentions_firebase() -> None:
    [finding] = check_ordinary_keys([_added("a.py", KEYS["google"])])

    assert finding.message.endswith(
        " Firebase web keys look the same and are public by design."
    )


@pytest.mark.parametrize(
    "text",
    [
        "sk-folding-cube-container-large",
        "sk-folding-cube-container-1234567",
        "sk-Folding-Cube-Container-Large",
        f'if "{HEADER}" in text:',
        HEADER + "\\n...",
        "ghp_" + "example" + BODY,
        "sk-" + "your-" + BODY,
    ],
)
def test_look_alikes_and_placeholders_are_skipped(text: str) -> None:
    assert _found(text) == []


def test_only_the_token_itself_is_judged_a_placeholder() -> None:
    assert _found(f"{OPENAI}  # example") == [1]


def test_a_second_key_on_the_line_is_not_hidden_by_the_first() -> None:
    github = KEYS["github"]
    findings = check_ordinary_keys([_added("a.json", f"{OPENAI} {github} {OPENAI}")])

    assert len(findings) == 2
    assert {f.message.split(": ")[1][:4] for f in findings} == {"sk-a", "ghp_"}


@pytest.mark.parametrize(
    "lines",
    [
        (HEADER, BODY),
        (f'KEY = "{HEADER}\\n"', f'    "{BODY}\\n"'),
        (f"key = '{HEADER}\\n' +", f"  '{BODY}\\n' +"),
        (f'"{HEADER} {BODY[:24]} {BODY[24:]}"',),
        (f'"{HEADER}\\\\n{BODY}"',),
    ],
)
def test_a_private_key_needs_material_right_after_the_header(lines: tuple[str, ...]) -> None:
    assert _found(*lines) == [1]


@pytest.mark.parametrize(
    "lines",
    [
        (HEADER,),
        (HEADER, "text", BODY),
        (HEADER, BODY[:39]),
        (HEADER + BODY[:20], BODY[:20]),
    ],
)
def test_a_private_key_header_alone_is_skipped(lines: tuple[str, ...]) -> None:
    assert _found(*lines) == []


def test_key_material_belongs_to_the_last_header_before_it() -> None:
    assert _found(f"{HEADER} {HEADER}", BODY) == [1]
    assert _found(f"{HEADER} x {HEADER}") == []


SHAPES = {**KEYS, "private-key": HEADER}


@pytest.mark.parametrize("key", SHAPES.values(), ids=SHAPES.keys())
def test_where_a_shape_counts_on_a_line(key: str) -> None:
    for before in ("", " ", '"', "'", "=", "(", ":", "/", ".", "-", "_"):
        for after in ("", " ", '"', "'", ")", ",", ";", "\\n"):
            text = before + key + after
            assert credential_spans(text) == [(len(before), len(before) + len(key))], text
            assert credential_tokens(text) == [key]
            assert has_credential_shape(text)
    for before in ("a", "Z", "0"):
        assert credential_spans(before + key) == []
        assert not has_credential_shape(before + key)
    assert credential_tokens(f"{key} {key}") == [key, key]


@pytest.mark.parametrize("text", ["eyJ" + BODY, f"eyJ{BODY}.{BODY}", f"eyJ{BODY}..{BODY}"])
def test_a_token_without_its_three_parts_is_no_credential(text: str) -> None:
    assert not has_credential_shape(text)
    assert credential_tokens(text) == [] and credential_spans(text) == []
    jwt = KEYS["jwt"]
    assert credential_tokens(f"{text} {jwt}") == [jwt]


@pytest.mark.parametrize(
    "piece",
    [
        "-eyJ",
        "eyJ-",
        "eyJa.",
        "-----BEGIN ",
        HEADER,
        HEADER + " " * 45,
        "AKIA-",
        "ghp_-",
        "github_pat_-",
        "sk-a ",
        "sk-folding-cube-container-large ",
        "xoxb- ",
        "AIza ",
        "sk_live_-",
        "rk_live_-",
        "glpat- ",
    ],
)
def test_repeated_starts_of_a_shape_cannot_hang_the_check(piece: str) -> None:
    text = piece * (400_000 // len(piece))

    started = time.perf_counter()
    _found(text, text)

    # Linear time is well under a second; quadratic time is over 20 seconds.
    assert time.perf_counter() - started < 5


def test_text_far_after_a_header_is_not_its_key() -> None:
    assert _found(f'f("{HEADER}");' + "g();" * 300 + BODY) == []


def test_a_header_without_a_key_does_not_hide_a_later_one() -> None:
    assert _found(f'x = "{HEADER}"; y = "{HEADER}\\n{BODY}"') == [1]
    assert _found(f'"{HEADER}" in text', "x = 1", HEADER, BODY) == [3]


@pytest.mark.parametrize(
    "path", ["tests/data/a.yaml", ".env.example"]
)
def test_tests_and_example_files_are_left_out(path: str) -> None:
    assert _found(OPENAI, path=path) == []


def test_only_added_lines_count(repo: Path, stage: Callable) -> None:
    stage({"a.yaml": f"key: {OPENAI}\nport: 1\n", "b.yaml": f"key: {OPENAI}\n"})
    git(repo, "commit", "-q", "-m", "old")
    stage({"a.yaml": f"key: {OPENAI}\nport: 2\n"})
    git(repo, "rm", "-q", "--cached", "b.yaml")

    assert _s4(_review(repo)) == []


def test_generated_files_and_long_lines_cannot_hide_a_key(repo: Path, stage: Callable) -> None:
    padding = "x" * 750
    stage(
        {
            "dist/app.min.js": f'var k="{OPENAI}"\n',
            "src/long.js": f'const a = 1;\nconst k = "{padding} {OPENAI} {padding}";\n',
        }
    )

    assert [(i.finding.path, i.finding.line) for i in _s4(_review(repo))] == [
        ("dist/app.min.js", 1),
        ("src/long.js", 2),
    ]


def test_a_note_accepts_a_key_in_yaml(repo: Path, stage: Callable) -> None:
    stage({"app.yaml": f"# {NOTE} RIP-S4 — public key of the demo\nkey: {OPENAI}\n"})

    report = _review(repo, block=True)

    [item] = report.findings
    assert item.accepted and item.reason == "public key of the demo"
    assert report.notes == 1
    assert report.exit_code == 1
    assert _review(repo, block=True, accept=True).exit_code == 0


def test_yaml_without_a_note_blocks_even_when_accepting(repo: Path, stage: Callable) -> None:
    stage({"app.yaml": f"key: {OPENAI}\n"})

    assert _review(repo).exit_code == 0
    assert _review(repo, block=True, accept=True).exit_code == 1


@pytest.mark.parametrize("name", ["settings.json", "book.ipynb", "rows.csv", "UPPER.JSON"])
def test_files_without_comments_need_only_accept_reviewed(
    repo: Path, stage: Callable, name: str
) -> None:
    stage({name: f'"{OPENAI}"\n'})

    assert _review(repo, block=True).exit_code == 1
    report = _review(repo, block=True, accept=True)
    assert report.exit_code == 0
    [item] = report.findings
    assert item.finding.check_id == "RIP-S4" and not item.accepted
    assert "RIP-S4" in render_text(report)


def test_other_notes_in_ordinary_files_are_ignored(repo: Path, stage: Callable) -> None:
    stage(
        {
            "a.yaml": f"# {NOTE} RIP-S4 — matches nothing at all\n"
            f"# {NOTE} RIP-T1 — quoted in a document\n"
            f"# {NOTE} RIP-S4\n"
            f"# {NOTE} RIP-T1 — a note for another check\n"
            f"key: {OPENAI}\n"
        }
    )

    report = _review(repo)

    [item] = report.findings
    assert item.finding.check_id == "RIP-S4" and not item.accepted
    assert report.notes == 0


def test_the_review_document_gives_no_finding(repo: Path, stage: Callable) -> None:
    name = "docs/architecture/backend/review.md"
    stage({name: (REPO_ROOT / name).read_text(encoding="utf-8")})

    assert _review(repo).findings == ()


def test_the_same_folders_of_another_project_are_checked(repo: Path, stage: Callable) -> None:
    own = {
        "backend/app/review/service.py": f"key = '{OPENAI}'\n",
        "backend/tests/review/test_a.py": f"key = '{OPENAI}'\nassert True\n",
    }
    stage(own)

    found = [(item.finding.check_id, item.finding.path) for item in _review(repo).findings]
    assert sorted(found) == [
        ("RIP-S1", "backend/tests/review/test_a.py"),
        ("RIP-S4", "backend/app/review/service.py"),
        ("RIP-T3", "backend/tests/review/test_a.py"),
    ]

    make_rip(stage)

    assert _review(repo).findings == ()


def test_files_nothing_reads_are_told_apart(repo: Path, stage: Callable) -> None:
    make_rip(stage)
    git(repo, "commit", "-qm", "rip")
    stage({"main.go": "package main\n", "backend/eval/review/x.diff": "text\n"})
    for name in ("logo.png", "src/blob.js", "dist/blob.js"):
        (repo / name).parent.mkdir(parents=True, exist_ok=True)
        (repo / name).write_bytes(b"\x00\x01")
        git(repo, "add", name)

    report = _review(repo)
    text = render_text(report)

    assert report.not_checked == {".diff": 1, ".go": 1, ".js": 2, ".png": 1}
    assert report.not_read == {".diff": 1, ".js": 2, ".png": 1}
    assert report.generated == ()
    assert json.loads(render_json(report))["not_read"] == report.not_read
    assert "Checked for keys only: 1 files (.go) — no other rules for these files." in text
    assert "In test files" not in text
    assert (
        "Not checked: 4 files (.diff, .js, .png) — not text, or part of RIP's own check rules."
        in text
    )


@pytest.mark.parametrize(
    "name", ["tests/data/a.txt", "tests/vendor.min.js", "tests/test_long.py"]
)
def test_the_report_says_what_is_checked_in_test_files(
    repo: Path, stage: Callable, name: str
) -> None:
    github = KEYS["github"]
    stage({name: f"{github}\n# {'x ' * 600}\n", "main.go": "package main\n"})

    report = _review(repo)

    assert report.findings == ()  # RIP-S1 looks at quoted and assigned values only
    assert report.keys_only_tests == 1
    assert json.loads(render_json(report))["keys_only_tests"] == 1
    assert "In test files, only quoted or assigned values are checked for keys." in render_text(
        report
    )
