"""Repository API tests."""

import os
from pathlib import Path

import pytest
from httpx import ASGITransport
from httpx import AsyncClient

from app.dependencies.providers import get_repository_service
from app.main import app
from app.repository.models import RepositoryEntry
from tests.conftest import TEST_API_TOKEN


@pytest.mark.asyncio
async def test_repository_summary_endpoint(
    tmp_path: Path,
) -> None:
    """Repository summary endpoint should succeed."""

    (tmp_path / "README.md").write_text(
        "hello",
        encoding="utf-8",
    )

    transport = ASGITransport(
        app=app,
    )

    async with AsyncClient(
        transport=transport,
        base_url="http://testserver",
        headers={
            "Authorization": f"Bearer {TEST_API_TOKEN}",
        },
    ) as client:
        response = await client.get(
            "/api/v1/repository/index",
            params={
                "root_directory": str(tmp_path),
            },
        )

    assert response.status_code == 200

    data = response.json()

    assert data["summary"]["files"] == 1
    assert data["summary"]["directories"] == 0
    assert data["summary"]["total_size_bytes"] == 5

    assert len(data["entries"]) == 1


@pytest.mark.asyncio
async def test_repository_index_serves_cache_until_refresh(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The index should be cached until the tree changes or refresh is set."""

    readme = tmp_path / "README.md"
    readme.write_text("hello", encoding="utf-8")
    original_mtime_ns = readme.stat().st_mtime_ns

    # Fast metadata is derived from the path and stat only, so a scan is
    # observed by counting enrichment calls on the shared service.
    extractor = get_repository_service()._metadata_extractor
    original = extractor.enrich_fast
    calls: list[str] = []

    def counting(entry: RepositoryEntry) -> RepositoryEntry:
        calls.append(entry.name)
        return original(entry)

    monkeypatch.setattr(extractor, "enrich_fast", counting)

    transport = ASGITransport(
        app=app,
    )

    async def fetch(client: AsyncClient, **extra: str) -> None:
        response = await client.get(
            "/api/v1/repository/index",
            params={
                "root_directory": str(tmp_path),
                **extra,
            },
        )

        assert response.status_code == 200

    async with AsyncClient(
        transport=transport,
        base_url="http://testserver",
        headers={
            "Authorization": f"Bearer {TEST_API_TOKEN}",
        },
    ) as client:
        await fetch(client)

        # Same size and mtime, different content: the tree looks unchanged.
        readme.write_bytes(bytes(5))
        os.utime(readme, ns=(original_mtime_ns, original_mtime_ns))

        await fetch(client)

        assert len(calls) == 1

        await fetch(client, refresh="true")

        assert len(calls) == 2
