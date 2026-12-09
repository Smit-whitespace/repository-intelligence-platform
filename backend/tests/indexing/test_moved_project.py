"""A project folder that was moved or copied keeps every file searchable.

Chunk ids do not include the project root, but every stored record carries
a ``root_directory`` and is looked up by it. After a move the store still
holds the old records under the old root, so the same ids must be stored
again under the new one. Real ChromaDB stores in temporary folders.
"""

import shutil
from collections.abc import Sequence
from pathlib import Path

import pytest

from app.indexing.freshness import FileHashCache, detect_changes
from app.indexing.indexer import RepositoryIndexer
from app.indexing.models import EmbeddingVector
from app.indexing.retrieval_models import SearchQuery
from app.indexing.retrieval_service import RetrievalService
from app.indexing.store_resolver import ProjectChromaStoreResolver
from app.repository.metadata import RepositoryMetadataExtractor
from app.repository.scanner import RepositoryScanner
from tests.indexing.conftest import CountingEmbedder, _index, _service


@pytest.fixture
def old_root(
    tmp_path: Path,
) -> Path:
    root = tmp_path / "before"

    root.mkdir()

    (root / "main.py").write_text(
        "def main():\n    return 'main'\n",
        encoding="utf-8",
    )

    (root / "utils.py").write_text(
        "def helper():\n    return 'helper'\n",
        encoding="utf-8",
    )

    return root


def _roots_in_store(
    root: Path,
    resolver: ProjectChromaStoreResolver,
) -> dict[str, set[str]]:
    """Map each ``root_directory`` stored under ``root``'s index to its files."""

    store = resolver.for_project(
        str(root.resolve()),
    )

    assert store is not None

    result = store._collection.get(  # noqa: SLF001
        include=["metadatas"],
    )

    by_root: dict[str, set[str]] = {}

    for metadata in result["metadatas"]:
        by_root.setdefault(
            str(metadata["root_directory"]),
            set(),
        ).add(
            Path(metadata["relative_path"]).as_posix(),
        )

    return by_root


def _changes_total(
    root: Path,
    resolver: ProjectChromaStoreResolver,
) -> int:
    return detect_changes(
        root.resolve(),
        RepositoryScanner(),
        RepositoryMetadataExtractor(),
        RepositoryIndexer(
            embedding_provider=CountingEmbedder(),
            vector_store_resolver=resolver,
        ),
        FileHashCache(),
    ).total


def _hits(
    root: Path,
    resolver: ProjectChromaStoreResolver,
) -> set[str]:
    response = RetrievalService(
        embedding_provider=CountingEmbedder(),
        vector_store_resolver=resolver,
    ).search(
        SearchQuery(
            query="helper",
            root_directory=str(root.resolve()),
        ),
    )

    return {
        result.metadata.relative_path.as_posix()
        for result in response.results
    }


def test_a_moved_project_is_found_under_its_new_root(
    old_root,
    tmp_path,
    resolver,
):
    _index(old_root, CountingEmbedder(), resolver)

    # A store must be closed before its folder can move on Windows.
    resolver.close_all()

    new_root = tmp_path / "after"

    shutil.move(old_root, new_root)

    _index(new_root, CountingEmbedder(), resolver)

    assert _roots_in_store(new_root, resolver) == {
        str(new_root.resolve()): {"main.py", "utils.py"},
    }

    assert _changes_total(new_root, resolver) == 0

    assert _hits(new_root, resolver) == {"main.py", "utils.py"}


def test_a_copied_project_leaves_the_original_store_untouched(
    old_root,
    tmp_path,
    resolver,
):
    _index(old_root, CountingEmbedder(), resolver)

    resolver.close_all()

    copy_root = tmp_path / "copy"

    shutil.copytree(old_root, copy_root)

    _index(copy_root, CountingEmbedder(), resolver)

    assert _roots_in_store(copy_root, resolver) == {
        str(copy_root.resolve()): {"main.py", "utils.py"},
    }

    assert _roots_in_store(old_root, resolver) == {
        str(old_root.resolve()): {"main.py", "utils.py"},
    }

    assert _changes_total(old_root, resolver) == 0

    assert _changes_total(copy_root, resolver) == 0


def test_a_run_where_every_file_fails_removes_nothing(
    old_root,
    tmp_path,
    resolver,
):
    _index(old_root, CountingEmbedder(), resolver)

    resolver.close_all()

    new_root = tmp_path / "after"

    shutil.move(old_root, new_root)

    class DownEmbedder(CountingEmbedder):
        def embed(
            self,
            texts: Sequence[str],
        ) -> list[EmbeddingVector]:
            raise RuntimeError("provider down")

    result = _service(DownEmbedder(), resolver).index_repository(
        new_root,
    )

    assert result.failed_files == 2

    assert _roots_in_store(new_root, resolver) == {
        str(old_root.resolve()): {"main.py", "utils.py"},
    }


def test_indexing_twice_without_a_move_embeds_nothing_the_second_time(
    old_root,
    resolver,
):
    _index(old_root, CountingEmbedder(), resolver)

    embedder = CountingEmbedder()

    result = _index(old_root, embedder, resolver)

    assert embedder.embedded == []

    assert result.unchanged_files == 2

    assert _roots_in_store(old_root, resolver) == {
        str(old_root.resolve()): {"main.py", "utils.py"},
    }


def test_updating_single_files_never_removes_leftovers(
    old_root,
    tmp_path,
    resolver,
):
    _index(old_root, CountingEmbedder(), resolver)

    resolver.close_all()

    new_root = tmp_path / "after"

    shutil.move(old_root, new_root)

    result = _service(CountingEmbedder(), resolver).update_files(
        new_root,
        ["main.py"],
        [],
    )

    assert result.done == ["main.py"]

    # main.py was stored again under the new root; utils.py was not part
    # of the update, so its old record stays until a full run.
    assert _roots_in_store(new_root, resolver) == {
        str(old_root.resolve()): {"utils.py"},
        str(new_root.resolve()): {"main.py"},
    }
