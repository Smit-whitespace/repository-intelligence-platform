"""Import rules and what was there before: deleted secret files, old versions RIP
could not read, and what the report says about the files it judged."""

import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from app.review import git as review_git
from app.review.report import render_json, render_text
from tests.review.conftest import git, stage_entry
from tests.review.test_import_rules import (
    FORBIDDEN,
    PROJECT,
    RULES,
    commit,
    places,
    review,
    rule,
)
from tests.review.test_import_rules_typescript import (
    ALIASES,
    BAD,
    PARTLY_READ,
    RULE,
    WEB,
    not_followed,
)

Stage = Callable[[dict[str, str]], None]

BUTTON = "web/ui/Button.tsx"
SERVICE = "chat/service.py"
UNREAD = "the version before this change could not be read ({}), so an import may not be new"


@pytest.fixture
def both(repo: Path, stage: Stage) -> Path:
    stage(PROJECT | WEB | {RULES: rule() + RULE})
    commit(repo)
    return repo


# --- a deleted secret file does not block, so it hides nothing -----------------------


@pytest.mark.parametrize("change", ["python", "typescript", "loosened", "no rules", "alone"])
def test_deleting_a_secret_file_skips_nothing(
    both: Path, stage: Stage, monkeypatch: pytest.MonkeyPatch, change: str
) -> None:
    stage({".env": "HIDDEN_TEXT=1\n"})
    commit(both)
    git(both, "rm", "-q", ".env")
    if change == "python":
        stage({SERVICE: FORBIDDEN})
    elif change == "typescript":
        stage({BUTTON: BAD})
    elif change == "loosened":
        stage({RULES: rule(exceptions=(SERVICE,)) + RULE})
    elif change == "no rules":
        git(both, "rm", "-q", RULES)
    answers: list[bytes] = []
    real_run = review_git.subprocess.run

    def recorded(*args: Any, **kwargs: Any) -> Any:
        completed = real_run(*args, **kwargs)
        answers.append(completed.stdout)
        return completed

    monkeypatch.setattr(review_git.subprocess, "run", recorded)

    report = review(both, block=True)

    expected = {
        "python": ["RIP-B1"],
        "typescript": ["RIP-B1"],
        "loosened": ["RIP-B2"],
        "no rules": ["RIP-B2", "RIP-B2"],
        "alone": [],
    }[change]
    assert [item.finding.check_id for item in report.findings] == expected
    assert report.not_run == ()
    assert report.exit_code == (1 if expected else 0)
    assert answers and not any(b"HIDDEN_TEXT" in answer for answer in answers)


def test_a_file_renamed_from_a_secret_one_still_skips_the_rules(both: Path, stage: Stage) -> None:
    stage({".env": "A=1\n"})
    commit(both)
    git(both, "mv", ".env", "settings.txt")

    report = review(both)

    assert [item.reason for item in report.not_run] == [
        "a staged secret file already blocks this commit"
    ]
    assert report.exit_code == 1


# --- an old version that could not be read or followed ----------------------------------


@pytest.mark.parametrize(
    ("path", "old", "new"),
    [
        # The import is in the part the parser skipped.
        (BUTTON, "const a = `${\n" + BAD, BAD),
        (BUTTON, PARTLY_READ + BAD, BAD),
        (SERVICE, FORBIDDEN + "print 'old'\n", FORBIDDEN + "print('new')\n"),
        (SERVICE, "import index.writer\nprint 'old'\n", "import index.writer\n"),
        (
            SERVICE,
            "import_module('index.writer')\nprint 'old'\n",
            "from importlib import import_module\nimport_module('index.writer')\n",
        ),
    ],
)
def test_an_import_named_in_an_unreadable_old_version_is_not_new(
    both: Path, stage: Stage, path: str, old: str, new: str
) -> None:
    stage({path: old})
    commit(both)

    stage({path: new})

    report = review(both, block=True)
    assert places(report) == []
    assert report.exit_code == 0


@pytest.mark.parametrize(
    ("path", "old", "new"),
    [
        (BUTTON, 'const a = f<typeof import("../features/chat2")>();\n', BAD),
        (BUTTON, PARTLY_READ + 'const url = "@/features/chat";\n', BAD),
        # Another name from a module that was followed.
        (BUTTON, PARTLY_READ + BAD.replace("send", "Chat"), BAD),
        (SERVICE, "index = 1\nWriter = 2\nprint 'old'\n", FORBIDDEN),
        (SERVICE, "from index.writer2 import Writer\nprint 'old'\n", FORBIDDEN),
        (SERVICE, "from .index.writer import Writer\nprint 'old'\n", FORBIDDEN),
        (SERVICE, "from store import index\nprint 'old'\n", "import index\n"),
        (SERVICE, "from index import other\nprint 'old'\n", "from index import writer\n"),
    ],
)
def test_an_import_the_unreadable_old_version_did_not_name_is_new(
    both: Path, stage: Stage, path: str, old: str, new: str
) -> None:
    stage({path: old})
    commit(both)

    stage({path: new})

    report = review(both, block=True)
    assert {item[:3] for item in places(report)} == {("RIP-B1", path, 1)}
    reason = "read only in part" if path == BUTTON else "syntax this Python cannot read"
    assert (path, 0, UNREAD.format(reason)) in not_followed(report)


@pytest.mark.parametrize("path", [BUTTON, SERVICE])
def test_an_old_version_without_text_is_named(both: Path, stage: Stage, path: str) -> None:
    text = BAD if path == BUTTON else FORBIDDEN
    stage({path: text + "\0"})
    commit(both)

    stage({path: text})

    report = review(both)
    assert places(report) == [("RIP-B1", path, 1, "current")] or places(report) == [
        ("RIP-B1", path, 1, "added")
    ]
    assert not_followed(report) == [(path, 0, UNREAD.format("not text"))]


def test_an_unreadable_old_version_is_silent_without_a_finding(both: Path, stage: Stage) -> None:
    stage({SERVICE: "a\0b"})
    commit(both)

    stage({SERVICE: "x = 1\n"})

    assert review(both).not_followed == ()


def test_an_import_whose_alias_was_repaired_is_not_new(both: Path, stage: Stage) -> None:
    stage({BUTTON: BAD, "web/tsconfig.json": "{"})
    commit(both)

    stage({BUTTON: "const a = 1;\n" + BAD, "web/tsconfig.json": ALIASES})
    assert places(review(both)) == []

    # Another module text, and another name from the same module, are new.
    stage({BUTTON: BAD + 'import chat from "../features/chat";\n'})
    assert places(review(both)) == [("RIP-B1", BUTTON, 2, "added")]
    stage({BUTTON: BAD + BAD.replace("send", "other")})
    assert places(review(both)) == [("RIP-B1", BUTTON, 2, "added")]


def test_a_name_whose_way_was_lost_before_is_not_new(both: Path, stage: Stage) -> None:
    lost = 'export * from "./gone";\n'
    stage({BUTTON: 'import { send } from "@/features";\n', "web/features/index.ts": lost})
    commit(both)

    stage(
        {
            BUTTON: 'const a = 1;\nimport { send } from "@/features";\n',
            "web/features/index.ts": WEB["web/features/index.ts"],
        }
    )

    assert places(review(both)) == []


def test_a_move_into_a_forbidden_folder_counts_although_the_old_alias_was_broken(
    both: Path, stage: Stage
) -> None:
    body = BAD + "export const a = 1;\nexport const b = 2;\n"
    stage({"web/lib/panel.tsx": body, "web/tsconfig.json": "{"})
    commit(both)

    git(both, "mv", "web/lib/panel.tsx", "web/ui/panel.tsx")
    stage({"web/tsconfig.json": ALIASES})

    assert places(review(both)) == [("RIP-B1", "web/ui/panel.tsx", 1, "current")]


# --- what the report says about the files it judged ---------------------------------------


def test_files_the_import_rules_judged_are_not_checked_for_keys_only(
    both: Path, stage: Stage
) -> None:
    stage(
        {
            RULES: rule() + RULE + rule("RIP", ("backend/app/review/**",), ("index/**",)),
            "web/ui/new.mts": BAD,
            "web/ui/OLD.TSX": BAD,
            "web/ui/dist/app.js": BAD,
            "web/ui/long.ts": f"{BAD}const a = '{'x ' * 600}';\n",
            "web/lib/free.mts": "",
            "backend/app/review/x.py": "",
            "main.go": "package main\n",
        }
    )

    report = review(both)
    text = render_text(report)

    assert (
        "Checked by the import rules, and otherwise for keys only: "
        "web/ui/OLD.TSX, web/ui/dist/app.js, web/ui/long.ts:2, web/ui/new.mts\n" in text
    )
    assert "Checked by the import rules only: backend/app/review/x.py\n" in text
    # No rule is about these.
    assert (
        "Checked for keys only: 3 files (.go, .mts, .toml) — no other rules for these files." in text
    )
    assert "generated or minified" not in text and "over 1,000 characters" not in text
    assert "Not checked:" not in text
    data = json.loads(render_json(report))
    assert data["import_rules_only"] == ["backend/app/review/x.py"]
    assert data["import_rules_and_keys"] == [
        "web/ui/OLD.TSX", "web/ui/dist/app.js", "web/ui/long.ts:2", "web/ui/new.mts",
    ]  # fmt: skip
    assert data["generated"] == ["web/ui/dist/app.js"]
    assert data["long_lines"] == [{"path": "web/ui/long.ts", "line": 2}]


def test_a_file_the_import_rules_could_not_read_stays_where_it_was(both: Path) -> None:
    stage_entry(both, "120000", "web/ui/link.mts", "x.mts")

    report = review(both)

    assert "import rules, and otherwise" not in render_text(report)
    assert report.not_checked == {".mts": 1}
