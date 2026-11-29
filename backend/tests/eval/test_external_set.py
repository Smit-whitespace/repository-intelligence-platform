"""Offline tests for the external-set collector and its measurement."""

import base64
import json
from pathlib import Path

import pytest

from eval.review import collect_external as collector
from eval.review.collect_external import (
    CollectError,
    Licence,
    Response,
    fetch_licence,
    is_accepted_licence,
    parse_pr_url,
    sanitise_diff,
)
from eval.review.external import (
    EXTERNAL_DIR,
    example_values_in,
    load_external_labels,
    run_external,
    staged_paths,
)
from eval.review.history import false_alarms_per_commit, unlabelled
from app.review.diff import parse_diff

TOKEN = "gh" + "p_" + "A1b2C3d4E5f6G7h8I9j0K1l2M3n4"
AWS = "AK" + "IA" + "ABCDEFGHIJKLMNOP"


class FakeClient:
    def __init__(self, reply: Response) -> None:
        self.reply = reply
        self.urls: list[str] = []

    def get(self, url: str, accept: str | None = None) -> Response:
        self.urls.append(url)
        return self.reply


def _licence_reply(spdx: str, text: str = "Licence text\n") -> Response:
    body = {"license": {"spdx_id": spdx}, "content": base64.b64encode(text.encode()).decode()}
    return Response(200, json.dumps(body).encode())


@pytest.mark.parametrize("spdx", ["MIT", "Apache-2.0", "BSD-2-Clause", "BSD-3-Clause", "ISC"])
def test_accepted_licences(spdx: str) -> None:
    assert is_accepted_licence(spdx)


@pytest.mark.parametrize(
    "spdx", ["GPL-3.0", "AGPL-3.0", "LGPL-2.1", "NOASSERTION", "Unlicense", "mit", "", None]
)
def test_refused_licences(spdx: str | None) -> None:
    assert not is_accepted_licence(spdx)


def test_fetch_licence_accepts_and_returns_text() -> None:
    client = FakeClient(_licence_reply("MIT", "MIT text\n"))
    assert fetch_licence(client, "o", "r") == Licence("MIT", "MIT text\n")
    assert client.urls == ["https://api.github.com/repos/o/r/license"]


@pytest.mark.parametrize("spdx", ["GPL-3.0", "NOASSERTION", "Other"])
def test_fetch_licence_refuses_other_licences(spdx: str) -> None:
    assert fetch_licence(FakeClient(_licence_reply(spdx)), "o", "r") is None


@pytest.mark.parametrize(
    "reply", [Response(404, b"{}"), Response(200, b"not json"), Response(200, b'{"license": null}')]
)
def test_fetch_licence_refuses_missing_or_broken_replies(reply: Response) -> None:
    assert fetch_licence(FakeClient(reply), "o", "r") is None


def test_parse_pr_url() -> None:
    assert parse_pr_url("https://github.com/o/r.js/pull/12") == ("o", "r.js", 12)
    with pytest.raises(CollectError):
        parse_pr_url("https://example.com/o/r/pull/1")


DIFF = (
    "diff --git a/app.py b/app.py\n--- a/app.py\n+++ b/app.py\n@@ -1 +1,2 @@\n x = 1\n"
    f'+KEY = "{TOKEN}"\n'
    "diff --git a/.env b/.env\nnew file mode 100644\n--- /dev/null\n+++ b/.env\n@@ -0,0 +1 @@\n"
    "+SECRET=plain\n"
    "diff --git a/old/id_rsa b/new/notes.txt\nsimilarity index 90%\n"
    "rename from old/id_rsa\nrename to new/notes.txt\n"
    "diff --git a/.env.example b/.env.example\n--- a/.env.example\n+++ b/.env.example\n"
    f"@@ -1 +1,2 @@\n A=1\n+AWS={AWS}\n"
)


def test_sanitise_drops_secret_sections_and_masks_tokens() -> None:
    text, dropped, masked = sanitise_diff(DIFF)

    assert dropped == 2  # .env, and the rename away from id_rsa
    assert masked == 2
    assert TOKEN not in text
    assert AWS not in text
    assert "SECRET=plain" not in text
    assert ".env b/.env" not in text
    assert "id_rsa" not in text
    assert "ghp_…(" in text
    assert "diff --git a/app.py b/app.py" in text
    assert "diff --git a/.env.example b/.env.example" in text


def test_sanitise_leaves_a_clean_diff_unchanged() -> None:
    clean = "diff --git a/a.py b/a.py\n--- a/a.py\n+++ b/a.py\n@@ -1 +1 @@\n-a\n+b\n"
    assert sanitise_diff(clean) == (clean, 0, 0)


def test_collect_writes_files_without_secrets(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    class Client:
        def get(self, url: str, accept: str | None = None) -> Response:
            if url.endswith("/license"):
                return _licence_reply("Apache-2.0")
            return Response(200, DIFF.encode())

    count = collector.collect(Client(), ["https://github.com/o/r/pull/3"], tmp_path, 1_000_000)

    assert count == 1
    saved = (tmp_path / "o__r__3.diff").read_text(encoding="utf-8")
    assert TOKEN not in saved and AWS not in saved
    assert (tmp_path / "licenses" / "o__r.txt").is_file()
    assert (tmp_path / "NOTICE.md").is_file()
    (source,) = json.loads((tmp_path / "sources.json").read_text(encoding="utf-8"))
    assert source["repository"] == "o/r" and source["licence"] == "Apache-2.0"


def test_collect_refuses_a_repository_with_a_refused_licence(tmp_path: Path) -> None:
    class Client:
        def get(self, url: str, accept: str | None = None) -> Response:
            return _licence_reply("GPL-3.0") if url.endswith("/license") else Response(200, DIFF.encode())

    assert collector.collect(Client(), ["https://github.com/o/r/pull/3"], tmp_path, 10**6) == 0
    assert not list(tmp_path.glob("*.diff"))


def test_staged_paths_read_status_from_headers() -> None:
    entries = {e.path: e for e in staged_paths(
        "diff --git a/n.py b/n.py\nnew file mode 100644\n"
        "diff --git a/d.py b/d.py\ndeleted file mode 100644\n"
        "diff --git a/a.py b/b.py\nrename from a.py\nrename to b.py\n"
        "diff --git a/m.py b/m.py\n--- a/m.py\n"
    )}
    assert entries["n.py"].status == "A"
    assert entries["d.py"].status == "D"
    assert (entries["b.py"].status, entries["b.py"].old_path) == ("R", "a.py")
    assert entries["m.py"].status == "M" and entries["m.py"].old_path is None


def test_example_values_come_from_example_files_in_the_diff() -> None:
    files = parse_diff(
        "diff --git a/.env.example b/.env.example\n--- a/.env.example\n+++ b/.env.example\n"
        "@@ -1 +1,3 @@\n A=1\n"
        "+API_TOKEN=realvalue12345\n+NAME=placeholder\n"
        "diff --git a/app.py b/app.py\n--- a/app.py\n+++ b/app.py\n@@ -1 +1,2 @@\n x=1\n"
        "+PASSWORD=notfromexample99\n"
    )
    assert example_values_in(files) == {"realvalue12345": ".env.example"}


def test_run_external_counts_and_needs_labels(tmp_path: Path) -> None:
    (tmp_path / "o__r__1.diff").write_text(
        "diff --git a/tests/test_a.py b/tests/test_a.py\n--- a/tests/test_a.py\n"
        "+++ b/tests/test_a.py\n@@ -1,2 +1,3 @@\n import pytest\n"
        "+@pytest.mark.skip\n def test_a():\n",
        encoding="utf-8",
    )
    result = run_external(tmp_path)

    assert result.commit_count == 1
    assert result.counts_by_check
    assert len(unlabelled(result, {})) == len(result.findings)
    keys = {f.key: "false" for _, f in result.findings}
    labels = {"o__r__1": keys}
    assert unlabelled(result, labels) == []
    assert false_alarms_per_commit(result, labels) == float(len(keys))


def test_committed_external_set_is_fully_labelled() -> None:
    if not list(EXTERNAL_DIR.glob("*.diff")):
        pytest.skip("external set not collected")
    result = run_external()
    assert unlabelled(result, load_external_labels()) == []
