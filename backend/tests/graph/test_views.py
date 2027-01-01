"""``file_graph``: what uses a file and what it uses, as the app and MCP give it."""

from collections.abc import Mapping
from dataclasses import replace

import pytest

from app.graph.snapshot import Readings, Snapshot, build_snapshot
from app.graph.views import DefinitionNotFoundError, FileGraph, GraphPlace, file_graph
from app.graph.wording import MAY_BE_INCOMPLETE

PROJECT = {
    "app/store.py": (
        "class Store:\n"
        "    def save(self):\n"
        "        return self.check()\n"
        "\n"
        "    def check(self):\n"
        "        return 1\n"
        "\n"
        "\n"
        "def open_store():\n"
        "    return Store()\n"
    ),
    "app/main.py": (
        "from app.store import open_store, Store\n"
        "\n"
        "\n"
        "def run(store: Store):\n"
        "    store.save()\n"
        "    return open_store()\n"
    ),
    "tests/test_store.py": (
        "from app.store import open_store\n\n\ndef test_it():\n    open_store()\n"
    ),
    "README.md": "# Hello\n",
}


def snapshot(files: Mapping[str, str] = PROJECT, **kwargs: object) -> Snapshot:
    return build_snapshot(files, Readings(), **kwargs)  # type: ignore[arg-type]


def test_a_file_has_both_lists_with_tests_last() -> None:
    graph = file_graph(snapshot(), "app/store.py", None)

    assert graph.language == "python"
    assert graph.definitions == ["Store", "Store.save", "Store.check", "open_store"]
    assert graph.used_by == [
        GraphPlace(
            path="app/main.py",
            lines=[1, 4, 5, 6],
            names=["Store", "open_store", "Store.save"],
            is_test=False,
        ),
        GraphPlace(
            path="tests/test_store.py", lines=[1, 5], names=["open_store"], is_test=True
        ),
    ]
    # What a file uses of itself is no answer to "what does it use".
    assert graph.uses == []
    assert graph.complete and not graph.reading and graph.files_missing == 0
    assert not graph.partly_read and not graph.truncated
    assert graph.note == MAY_BE_INCOMPLETE


def test_what_a_file_uses_gives_the_lines_where_that_is_defined() -> None:
    graph = file_graph(snapshot(), "app/main.py", None)

    assert graph.uses == [
        GraphPlace(
            path="app/store.py",
            lines=[1, 2, 9],
            names=["Store", "Store.save", "open_store"],
            is_test=False,
        ),
    ]


def test_a_name_narrows_both_lists_and_counts_uses_in_its_own_file() -> None:
    graph = file_graph(snapshot(), "app/store.py", "Store.check")

    assert graph.name == "Store.check"
    assert [(place.path, place.lines) for place in graph.used_by] == [("app/store.py", [3])]
    assert graph.uses == []

    caller = file_graph(snapshot(), "app/store.py", "Store.save")
    assert [(place.path, place.names) for place in caller.uses] == [
        ("app/store.py", ["Store.check"])
    ]


def test_a_class_answers_for_its_methods_but_not_for_its_own_code() -> None:
    graph = file_graph(snapshot(), "app/store.py", "Store")

    assert [(place.path, place.lines) for place in graph.used_by] == [
        ("app/main.py", [1, 4, 5]),
        ("app/store.py", [10]),
    ]
    assert graph.uses == []


def test_a_name_that_the_file_does_not_have_is_an_error_that_names_it() -> None:
    with pytest.raises(DefinitionNotFoundError, match="gone.*app/store.py"):
        file_graph(snapshot(), "app/store.py", "gone")


def test_a_framework_call_is_named() -> None:
    files = {"api.py": "@router.post('/x')\ndef create():\n    pass\n"}

    assert file_graph(snapshot(files), "api.py", "create").called_by == "@router.post"
    assert file_graph(snapshot(files), "api.py", None).called_by is None


def test_a_file_in_no_language_of_the_graph_has_no_language() -> None:
    graph = file_graph(snapshot(), "README.md", None)

    assert graph.language is None
    assert graph.definitions == [] and graph.used_by == [] and graph.uses == []
    assert not graph.partly_read


def test_a_part_of_a_project_is_not_complete_and_says_how_much_is_missing() -> None:
    part = replace(snapshot(deadline=0.0), reading=True)
    graph = file_graph(part, "app/store.py", "Store")

    assert graph.reading and not graph.complete
    assert graph.files_missing == 3
    # Not reached yet, which says nothing of the file or of the name.
    assert graph.language == "python" and not graph.partly_read
    assert graph.not_read == []


def test_a_file_that_was_left_out_for_good_was_not_read() -> None:
    graph = file_graph(snapshot(deadline=0.0), "app/store.py", None)

    assert not graph.reading and not graph.complete
    assert graph.partly_read
    assert graph.not_read == ["app/store.py"]


def test_a_file_that_is_no_valid_code_is_named_first_among_what_was_not_read() -> None:
    files = {**PROJECT, "app/broken.py": "def (:\n", "app/a.py": "def (:\n"}
    graph = file_graph(snapshot(files, not_read=["big.py"]), "app/broken.py", None)

    assert graph.partly_read
    assert graph.not_read == ["app/broken.py", "big.py", "app/a.py"]


def test_an_import_that_leads_nowhere_is_given_by_its_place_not_its_text() -> None:
    files = {"a.ts": 'import { x } from "./missing";\n', "b.ts": "export const y = 1;\n"}

    assert file_graph(snapshot(files), "b.ts", None).not_read == ["a.ts:1"]


def test_at_most_20_unread_files_are_named() -> None:
    graph = file_graph(
        snapshot(not_read=[f"big{n}.py" for n in range(30)]), "app/store.py", None
    )

    assert len(graph.not_read) == 20


def test_both_lists_end_at_200_places_and_say_so() -> None:
    calls = "".join("    f()\n" for _ in range(150))
    files = {
        "f.py": "def f():\n    pass\n",
        **{f"m{n}.py": f"from f import f\n\n\ndef g():\n{calls}" for n in range(3)},
    }
    graph: FileGraph = file_graph(snapshot(files), "f.py", None)

    assert sum(len(place.lines) for place in graph.used_by) == 200
    assert [place.path for place in graph.used_by] == ["m0.py", "m1.py"]
    assert graph.truncated
