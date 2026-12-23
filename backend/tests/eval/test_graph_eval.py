"""Tests for the graph measurement: matching, arithmetic and exit codes.

The sets are made by hand. What mypy and TypeScript say is not tested here.
"""

import json
from pathlib import Path

import pytest

from app.graph.snapshot import Readings, build_snapshot
from eval.graph import __main__ as command
from eval.graph.compare import (
    PYTHON,
    TYPESCRIPT,
    Answer,
    Kind,
    Listed,
    Place,
    Score,
    ToolMissing,
    compare,
    listed_uses,
)

SHOP = "backend/app/shop.py"
USER = "backend/app/user.py"
TEST = "backend/tests/test_shop.py"

DEFINITIONS: dict[tuple[str, str], Kind] = {
    (SHOP, "buy"): "function",
    (SHOP, "LIMIT"): "value",
    (SHOP, "Shop"): "class",
    (SHOP, "Shop.__init__"): "method",
    (SHOP, "Shop.open"): "method",
    (SHOP, "Shop._close"): "method",
    (SHOP, "Store"): "class",
    (SHOP, "Store.get"): "method",
}


def place(name: str, path: str = USER, line: int = 1) -> Place:
    return (SHOP, name), path, line


def listed(*places: Place) -> Listed:
    return Listed(DEFINITIONS, frozenset(places), {}, frozenset({SHOP, USER, TEST}))


def answer(*places: Place) -> Answer:
    return Answer(
        places=frozenset(places),
        interface_methods=frozenset({(SHOP, "Store.get")}),
        files=frozenset({SHOP, USER, TEST}),
    )


def scores(mine: Listed, theirs: Answer) -> dict[str, tuple[int, int, int]]:
    return {
        item.row.name: (item.score.listed, item.score.expected, item.score.both)
        for item in compare(PYTHON, mine, theirs).rows
    }


def test_precision_and_recall() -> None:
    score = Score(listed=8, expected=10, both=6)

    assert score.precision == 0.75
    assert score.recall == 0.6


def test_nothing_listed_or_expected_has_no_share() -> None:
    assert Score(listed=0, expected=3, both=0).precision is None
    assert Score(listed=0, expected=3, both=0).recall == 0.0
    assert Score(listed=3, expected=0, both=0).recall is None


def test_a_use_matches_by_file_line_and_target() -> None:
    right = place("buy", USER, 4)

    for other in (place("buy", TEST, 4), place("buy", USER, 5), place("LIMIT", USER, 4)):
        result = compare(PYTHON, listed(other), answer(right))

        assert result.wrong == (other,)
        assert result.missed == (right,)

    result = compare(PYTHON, listed(right), answer(right))

    assert (result.wrong, result.missed) == ((), ())


def test_each_use_is_in_the_rows_of_its_kind() -> None:
    every = [place(name, USER, line) for line, (_, name) in enumerate(DEFINITIONS)]
    in_test = place("Shop.open", TEST, 9)
    found = scores(listed(*every, in_test), answer(*every, in_test))

    assert found == {
        "All uses": (9, 9, 9),
        "Functions": (1, 1, 1),
        "Classes": (2, 2, 2),
        "Constructors": (1, 1, 1),
        "Public methods outside tests": (1, 1, 1),
        "Methods outside tests": (3, 3, 3),
        "Interface methods": (1, 1, 1),
        "All methods": (4, 4, 4),
        "Other top-level names": (1, 1, 1),
    }


def test_typescript_rows() -> None:
    path = "frontend/src/a.ts"
    definitions: dict[tuple[str, str], Kind] = {
        (path, "load"): "function",
        (path, "View"): "class",
        (path, "View.constructor"): "method",
        (path, "View.render"): "method",
        (path, "Props"): "value",
        (path, "api"): "value",
        (path, "api.get"): "method",
        (path, "api.url"): "value",
    }
    uses = frozenset((key, path, line) for line, key in enumerate(definitions, 1))
    on_interface = ((path, "Props.onClose"), path, 50)
    result = compare(
        TYPESCRIPT,
        Listed(definitions, uses, {}, frozenset({path})),
        Answer(uses | {on_interface}, frozenset({on_interface[0]}), frozenset({path})),
    )

    assert {item.row.name: (item.score.listed, item.score.expected) for item in result.rows} == {
        "All uses": (8, 8),
        "Top-level names": (4, 4),
        "Functions": (1, 1),
        "Classes": (1, 1),
        "Constructors": (1, 1),
        "Methods": (1, 1),
        "Interface methods": (0, 1),
        "Fields and members of objects": (2, 2),
    }
    # The graph has no such definition, so it is no missed use of one.
    assert result.missed == ()


def test_what_only_the_oracle_defines_is_counted_apart() -> None:
    field = ((SHOP, "Shop.name"), USER, 3)
    result = compare(PYTHON, listed(place("buy")), answer(place("buy"), field))

    assert result.missed == ()
    assert result.not_defined == 1


def test_only_files_that_both_read_are_compared() -> None:
    mine = listed(place("buy"), place("buy", TEST))
    theirs = Answer(frozenset({place("buy")}), frozenset(), frozenset({SHOP, USER}))
    result = compare(PYTHON, mine, theirs)

    assert result.wrong == ()
    assert result.not_compared == (TEST,)


def test_the_limits() -> None:
    def failed(both: int, name: str) -> list[str]:
        """What is missed if ``both`` of 100 expected uses are listed."""

        uses = [place(name, USER, line) for line in range(100)]
        result = compare(PYTHON, listed(*uses[:both]), answer(*uses))

        return [item.row.name for item in result.rows if item.is_missed]

    assert failed(95, "buy") == []
    assert failed(94, "buy") == ["Functions"]
    assert failed(90, "Shop.open") == []
    assert failed(89, "Shop.open") == ["Public methods outside tests", "Methods outside tests"]


def test_too_many_wrong_uses_miss_the_limit() -> None:
    uses = [place("LIMIT", USER, line) for line in range(100)]

    def is_missed(right: int) -> bool:
        return compare(PYTHON, listed(*uses), answer(*uses[:right])).is_missed

    assert not is_missed(95)
    assert is_missed(94)


def test_planted_mistakes_move_the_numbers() -> None:
    uses = [place("buy", USER, line) for line in range(200)]
    wrong = [place("buy", TEST, line) for line in range(10)]
    before = compare(PYTHON, listed(*uses), answer(*uses))
    after = compare(PYTHON, listed(*uses[10:], *wrong), answer(*uses))

    assert before.rows[0].score == Score(200, 200, 200)
    assert after.rows[0].score == Score(200, 200, 190)
    assert set(after.wrong) == set(wrong)
    assert set(after.missed) == set(uses[:10])


def test_files_get_the_names_that_imports_use(tmp_path: Path) -> None:
    from eval.graph.python_oracle import _modules

    modules, starts = _modules(
        tmp_path,
        [
            "backend/app/__init__.py",
            "backend/app/chat/models.py",  # a folder without __init__.py
            "backend/app/core/__init__.py",
            "backend/not-a-name.py",
            "tools/run.py",
        ],
    )

    assert modules == {
        "app": "backend/app/__init__.py",
        "app.chat.models": "backend/app/chat/models.py",
        "app.core": "backend/app/core/__init__.py",
        "run": "tools/run.py",
    }
    assert starts == [str(tmp_path / "backend")]


PROJECT = {
    "shop.py": (
        "class Base:\n"
        "    def go(self) -> None: ...\n"
        "class Shop(Base):\n"
        "    def go(self) -> None: ...\n"
        "def run(shop: Base) -> None:\n"
        "    shop.go(); shop.go()\n"
    ),
    "user.py": "from shop import run\nrun(None)\n",
    "a.ts": "export const load = () => 1;\n",
    "b.ts": 'import { load } from "./a";\nload();\n',
}


def test_what_the_oracle_cannot_confirm_is_counted_apart() -> None:
    snapshot = build_snapshot(PROJECT, Readings())
    python = listed_uses(snapshot, PYTHON)

    assert python.places == {
        (("shop.py", "Base"), "shop.py", 3),
        (("shop.py", "Base.go"), "shop.py", 6),
        (("shop.py", "run"), "user.py", 2),
    }
    assert python.unconfirmed == {
        "import": 1,
        "type": 1,
        "through a base class or an override": 1,
    }
    assert python.files == {"shop.py", "user.py"}


def test_typescript_imports_are_compared() -> None:
    found = listed_uses(build_snapshot(PROJECT, Readings()), TYPESCRIPT)

    assert found.places == {(("a.ts", "load"), "b.ts", line) for line in (1, 2)}
    assert found.unconfirmed == {}


def _project(folder: Path) -> Path:
    for name, text in PROJECT.items():
        (folder / name).write_text(text, encoding="utf-8")

    return folder


def _agree(snapshot: Listed) -> Answer:
    return Answer(snapshot.places, frozenset(), snapshot.files)


@pytest.fixture
def agreeing(monkeypatch: pytest.MonkeyPatch) -> None:
    """Oracles that say what the graph says."""

    def ask(language: object, listed: Listed, *_: object) -> Answer:
        return _agree(listed)

    monkeypatch.setattr(command, "ask_oracle", ask)


@pytest.mark.usefixtures("agreeing")
def test_the_command_ends_with_0(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    root = _project(tmp_path)

    assert command.main(["--root", str(root)]) == 0

    printed = capsys.readouterr().out

    assert "Python" in printed and "TypeScript" in printed
    assert "100.00%" in printed


def test_a_missing_tool_is_said_and_the_other_language_measured(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def ask(language: object, listed: Listed, *_: object) -> Answer:
        if language is PYTHON:
            raise ToolMissing("mypy is not installed")

        return _agree(listed)

    monkeypatch.setattr(command, "ask_oracle", ask)

    assert command.main(["--root", str(_project(tmp_path))]) == 2

    printed = capsys.readouterr().out

    assert "Python: not measured: mypy is not installed" in printed
    assert "Top-level names" in printed


def test_a_missed_number_ends_with_1(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def ask(language: object, listed: Listed, *_: object) -> Answer:
        more = {(("shop.py", "run"), "shop.py", line) for line in range(50, 70)}

        return Answer(listed.places | more, frozenset(), listed.files)

    monkeypatch.setattr(command, "ask_oracle", ask)

    assert command.main(["--root", str(_project(tmp_path))]) == 1


def test_an_oracle_that_finds_nothing_is_not_believed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def ask(language: object, listed: Listed, *_: object) -> Answer:
        return Answer(frozenset(), frozenset(), listed.files)

    monkeypatch.setattr(command, "ask_oracle", ask)

    assert command.main(["--root", str(_project(tmp_path))]) == 2
    assert "not measured" in capsys.readouterr().out


@pytest.mark.usefixtures("agreeing")
def test_the_saved_result_holds_no_code(tmp_path: Path) -> None:
    root = _project(tmp_path)
    target = tmp_path / "result" / "graph.json"

    assert command.main(["--root", str(root), "--json", str(target)]) == 0

    text = target.read_text(encoding="utf-8")
    saved = json.loads(text)

    assert saved["languages"]["Python"]["rows"][0]["name"] == "All uses"
    assert "shop.go()" not in text


@pytest.mark.usefixtures("agreeing")
def test_a_language_without_files_is_skipped(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / "shop.py").write_text(PROJECT["shop.py"], encoding="utf-8")

    assert command.main(["--root", str(tmp_path)]) == 0
    assert "TypeScript: no files" in capsys.readouterr().out
