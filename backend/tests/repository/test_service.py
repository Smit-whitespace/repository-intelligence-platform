"""Tests for repository service."""

from pathlib import Path

import pytest

from app.repository.exceptions import RepositoryScanError
from app.repository.metadata import RepositoryMetadataExtractor
from app.repository.scanner import RepositoryScanner
from app.repository.service import RepositoryService


def test_build_index(
    tmp_path: Path,
) -> None:
    """Repository index should be built."""

    (tmp_path / "README.md").write_text(
        "hello",
        encoding="utf-8",
    )

    service = RepositoryService(
        scanner=RepositoryScanner(),
        metadata_extractor=RepositoryMetadataExtractor(),
    )

    index = service.build_index(
        tmp_path,
    )

    assert index.summary.files == 1
    assert index.summary.directories == 0
    assert index.summary.total_size_bytes == 5
    assert len(index.entries) == 1

def test_build_manifest(
    tmp_path: Path,
) -> None:
    """Repository manifest should separate files and directories."""

    (tmp_path / "src").mkdir()

    (tmp_path / "src" / "main.py").write_text(
        "print('hello')",
        encoding="utf-8",
    )

    service = RepositoryService(
        scanner=RepositoryScanner(),
        metadata_extractor=RepositoryMetadataExtractor(),
    )

    manifest = service.build_manifest(
        tmp_path,
    )

    assert len(manifest.directories) == 1
    assert len(manifest.files) == 1


def _counting_service(
    monkeypatch: pytest.MonkeyPatch,
) -> tuple[RepositoryService, list[str]]:
    """Return a service whose fast enrichment calls are recorded."""

    service = RepositoryService(
        scanner=RepositoryScanner(),
        metadata_extractor=RepositoryMetadataExtractor(),
    )
    calls: list[str] = []
    original = service._metadata_extractor.enrich_fast

    def counting(entry):  # type: ignore[no-untyped-def]
        calls.append(entry.name)
        return original(entry)

    monkeypatch.setattr(
        service._metadata_extractor,
        "enrich_fast",
        counting,
    )

    return service, calls


def test_cached_index_reuses_scan_when_tree_unchanged(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An unchanged tree should be enriched only once."""

    (tmp_path / "README.md").write_text("hello", encoding="utf-8")
    service, calls = _counting_service(monkeypatch)

    first = service.cached_index(tmp_path)
    second = service.cached_index(tmp_path)

    assert len(calls) == 1
    assert first == second


def test_cached_index_rescans_after_file_added(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Adding a file should invalidate the cache."""

    (tmp_path / "README.md").write_text("hello", encoding="utf-8")
    service, _ = _counting_service(monkeypatch)

    assert service.cached_index(tmp_path).summary.files == 1

    (tmp_path / "main.py").write_text("print(1)", encoding="utf-8")

    assert service.cached_index(tmp_path).summary.files == 2


def test_cached_index_rescans_after_size_change(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Changing a file's size should invalidate the cache."""

    readme = tmp_path / "README.md"
    readme.write_text("hello", encoding="utf-8")
    service, _ = _counting_service(monkeypatch)

    before = service.cached_index(tmp_path).summary.total_size_bytes

    readme.write_text("hello world", encoding="utf-8")

    after = service.cached_index(tmp_path).summary.total_size_bytes

    assert before == 5
    assert after == 11


def test_cached_index_refresh_forces_rescan(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """refresh=True should rescan even when nothing changed."""

    (tmp_path / "README.md").write_text("hello", encoding="utf-8")
    service, calls = _counting_service(monkeypatch)

    service.cached_index(tmp_path)
    service.cached_index(tmp_path, refresh=True)

    assert len(calls) == 2


def test_cached_index_missing_root_raises(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A removed root should raise even when it was cached."""

    root = tmp_path / "repo"
    root.mkdir()
    (root / "README.md").write_text("hello", encoding="utf-8")
    service, _ = _counting_service(monkeypatch)

    service.cached_index(root)

    (root / "README.md").unlink()
    root.rmdir()

    with pytest.raises(RepositoryScanError):
        service.cached_index(root)
