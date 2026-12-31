"""The measurement of ``--impact`` over a history, on a history made for it."""

import subprocess
from pathlib import Path

from eval.graph.impact_history import NOT_EXPLAINED, measure

MODEL = "def run(a):\n    return a\n\n\ndef gone(): ...\n"
USER = "from app.model import run\n\n\ndef go():\n    return run(1)\n"
FIRST = {
    "app/model.py": MODEL,
    "app/user.py": USER,
    "app/forgotten.py": USER,
    "app/other.py": "from app.model import gone\n\nNOTE = 'run'\n",
    "app/own.py": "def run(): ...\n",
    "app/hidden.py": "def go(thing):\n    return thing.run(1)\n",
}
SECOND = {
    "app/model.py": MODEL.replace("run(a)", "run(a, b)").replace("def gone(): ...\n", ""),
    "app/user.py": USER.replace("run(1)", "run(1, 2)"),
    "app/other.py": "NOTE = 'run it'\n",
    "app/own.py": "def run(x): ...\n",
    "app/hidden.py": "def go(thing):\n    return thing.run(1, 2)\n",
}


def _commit(repo: Path, files: dict[str, str]) -> None:
    for path, text in files.items():
        (repo / path).parent.mkdir(exist_ok=True)
        (repo / path).write_text(text, encoding="utf-8")
    for args in (["add", "."], ["commit", "-qm", "x", "--no-verify"]):
        subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True)


def test_the_list_is_compared_with_what_the_commit_changed(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    for args in (
        ["init", "-q"],
        ["config", "user.name", "Test"],
        ["config", "user.email", "test@example.com"],
    ):
        subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True)
    _commit(repo, FIRST)
    _commit(repo, SECOND)
    _commit(repo, {"notes.md": "x\n"})

    result = measure(repo, limit=10)

    # The first commit has nothing to compare with.
    [notes, change] = result.seen
    assert (notes.has_source, notes.is_empty) == (False, True)
    assert (change.has_source, change.is_empty, change.places) == (True, False, 1)

    by_model = {
        (place.path, place.line): (place.cause, place.is_edited)
        for place in result.places
        if place.changed == "app/model.py"
    }
    assert by_model == {
        ("app/forgotten.py", 5): ("", False),
        ("app/user.py", 5): ("", True),
        ("app/other.py", 1): ("", True),
        ("app/other.py", 3): ("its file is listed, by another line", True),
        ("app/own.py", 1): ("a definition of its own with this name", True),
        ("app/hidden.py", 2): (NOT_EXPLAINED, True),
    }
