"""HTTP tests for the Workspace endpoints, using the real wiring."""

import time
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.core.storage.locations import project_metadata_path
from app.dependencies.providers import get_code_graph
from app.graph.service import CodeGraphService
from app.main import app
from app.workspace.service import RepositoryWorkspace

client = TestClient(
    app,
)


@pytest.fixture
def project(
    tmp_path: Path,
) -> Path:
    metadata_path = project_metadata_path(
        tmp_path,
    )

    metadata_path.parent.mkdir(
        parents=True,
    )

    metadata_path.write_bytes(
        b"{}",
    )

    (tmp_path / "main.py").write_bytes(
        b"class App:\n    def run(self):\n        return 'ok'\n",
    )

    (tmp_path / "blob.bin").write_bytes(
        b"\x00\x01\x02",
    )

    return tmp_path


def _get(
    endpoint: str,
    root: Path,
    **params: object,
):
    return client.get(
        f"/api/v1/workspace/{endpoint}",
        params={
            "root_directory": str(
                root,
            ),
            **params,
        },
    )


def test_read_file(
    project: Path,
) -> None:
    response = _get(
        "file",
        project,
        path="main.py",
        start_line=2,
        end_line=2,
    )

    assert response.status_code == 200

    assert response.json()["content"] == "    def run(self):\n"


def test_tree_text_symbols_and_semantic(
    project: Path,
) -> None:
    tree = _get("tree", project)

    assert tree.status_code == 200

    assert "main.py" in [entry["path"] for entry in tree.json()["entries"]]

    text = _get("search/text", project, query="return")

    assert text.json()["matches"][0]["line"] == 3

    symbols = _get("symbols", project, query="App.run")

    assert symbols.json()["symbols"][0]["kind"] == "method"

    semantic = _get("search/semantic", project, query="run the app")

    assert semantic.status_code == 200

    assert semantic.json()["indexed"] is False

    assert semantic.json()["hits"] == []

    assert semantic.json()["index"]["state"] == "not_indexed"


@pytest.mark.parametrize(
    ("params", "status_code"),
    [
        ({"path": "../escape.txt"}, 400),
        ({"path": ".git/config"}, 400),
        ({"path": "missing.py"}, 404),
        ({"path": "blob.bin"}, 415),
        ({"path": "main.py", "start_line": 0}, 400),
    ],
)
def test_read_file_error_statuses(
    project: Path,
    params: dict,
    status_code: int,
) -> None:
    response = _get(
        "file",
        project,
        **params,
    )

    assert response.status_code == status_code

    assert "detail" in response.json()


def test_unregistered_root_is_forbidden(
    tmp_path: Path,
) -> None:
    response = _get(
        "tree",
        tmp_path,
    )

    assert response.status_code == 403


def test_invalid_symbol_match_mode_is_a_validation_error(
    project: Path,
) -> None:
    response = _get(
        "symbols",
        project,
        query="App",
        match="fuzzy",
    )

    assert response.status_code == 422


def test_the_graph_of_a_project_that_is_no_git_repository(
    project: Path,
) -> None:
    (project / "start.py").write_bytes(
        b"from main import App\n\nApp().run()\n",
    )

    (project / "notes.md").write_bytes(
        b"# Notes\n",
    )

    graph = _get("graph", project, path="main.py").json()

    assert graph["language"] == "python"

    assert graph["definitions"] == ["App", "App.run"]

    assert graph["used_by"] == [
        {
            "path": "start.py",
            "lines": [1, 3],
            "names": ["App", "App.run"],
            "is_test": False,
        },
    ]

    assert graph["complete"] is True

    assert graph["reading"] is False

    method = _get("graph", project, path="main.py", name="App.run").json()

    assert method["name"] == "App.run"

    assert method["used_by"][0]["lines"] == [3]

    notes = _get("graph", project, path="notes.md").json()

    assert notes["language"] is None


@pytest.mark.parametrize(
    "path",
    [
        "missing.py",
        "../escape.txt",
        ".git/config",
        ".env",
    ],
)
def test_the_graph_refuses_a_path_as_the_file_route_does(
    project: Path,
    path: str,
) -> None:
    (project / ".env").write_bytes(
        b"API_KEY=TODO\n",
    )

    refused = _get("graph", project, path=path)

    file = _get("file", project, path=path)

    assert refused.status_code == file.status_code >= 400

    assert refused.json() == file.json()


def test_the_graph_of_an_unknown_name_is_a_404_that_names_it(
    project: Path,
) -> None:
    response = _get("graph", project, path="main.py", name="App.stop")

    assert response.status_code == 404

    assert "App.stop" in response.json()["detail"]


def test_the_graph_says_that_it_is_from_before_a_slow_second_reading(
    project: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service = CodeGraphService(recheck_seconds=0, newer_seconds=0.05)

    monkeypatch.setitem(
        app.dependency_overrides,
        get_code_graph,
        lambda: service,
    )

    first = _get("graph", project, path="main.py").json()

    assert first["outdated"] is False

    texts = RepositoryWorkspace.texts

    def slowly(
        self: RepositoryWorkspace,
    ) -> Iterator[tuple[str, str | None]]:
        time.sleep(0.5)
        yield from texts(self)

    monkeypatch.setattr(RepositoryWorkspace, "texts", slowly)

    (project / "main.py").write_bytes(b"class Other: ...\n")

    second = _get("graph", project, path="main.py").json()

    assert second == first | {"outdated": True}
