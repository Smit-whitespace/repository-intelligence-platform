"""ChromaDB vector store."""

import gc
from collections.abc import Sequence
from pathlib import Path
from typing import Any, cast

import chromadb
from chromadb import Collection
from chromadb.api import ClientAPI
from chromadb.config import Settings as ChromaSettings

from app.indexing.models import (
    EmbeddingVector,
    IndexedChunk,
)
from app.indexing.retrieval_models import SearchHit
from app.indexing.stores import VectorStore
from app.repository.models import (
    ChunkBoundary,
    ChunkType,
    RepositoryChunkMetadata,
)


class ChromaVectorStore(VectorStore):
    """Persistent ChromaDB-backed vector store.

    The persist directory is provided explicitly by the caller and is
    derived from the project root (``<root>/.rip/index/chroma``),
    never from the process working directory.
    """

    def __init__(
        self,
        persist_directory: Path,
        collection_name: str,
    ) -> None:
        """Initialize the ChromaDB client."""

        self._client: ClientAPI = chromadb.PersistentClient(
            path=str(
                persist_directory,
            ),
            # Offline-first (ADR-0001): never send usage telemetry.
            settings=ChromaSettings(
                anonymized_telemetry=False,
            ),
        )

        self._collection: Collection = self._client.get_or_create_collection(
            name=collection_name,
        )

    def close(self) -> None:
        """Stop the ChromaDB system and release its file handles.

        Chroma 1.x clients keep the persistence database open for the
        lifetime of the process; stopping the backing system releases
        the underlying file handles so project directories can be
        removed or moved. Safe to call more than once.
        """

        if not hasattr(
            self,
            "_client",
        ):
            return

        try:
            system = getattr(
                self._client,
                "_system",
                None,
            )
        except (KeyError, AttributeError):
            system = None

        if system is not None:
            system.stop()

        # Chroma's native backend releases the SQLite file only when its
        # client objects are freed, not when stop() returns. On Windows a
        # lingering handle blocks deleting or moving the project, so drop
        # the references and collect them now.
        del self._collection
        del self._client

        gc.collect()

    def add(
        self,
        chunks: Sequence[IndexedChunk],
    ) -> None:
        """Store indexed chunks, replacing any record with the same id.

        A chunk id does not include the project root, so after a project
        folder moves, an unchanged file has the ids it had before. Chroma's
        ``add`` ignores an id it already holds, which would leave that
        record under the old root; ``upsert`` moves it to the current one.
        """

        if not chunks:
            return

        self._collection.upsert(
            ids=[chunk.chunk_id for chunk in chunks],
            documents=[chunk.content for chunk in chunks],
            embeddings=cast(
                list[Sequence[float]],
                [chunk.embedding.values for chunk in chunks],
            ),
            metadatas=[
                {
                    **chunk.metadata.model_dump(
                        mode="json",
                    ),
                    **chunk.boundary.model_dump(
                        mode="json",
                    ),
                }
                for chunk in chunks
            ],
        )

    def search(
        self,
        query_embedding: EmbeddingVector,
        limit: int = 10,
        where: dict | None = None,
    ) -> list[SearchHit]:
        """Return the most similar indexed chunks."""

        raw_result = cast(
            dict[str, Any],
            self._collection.query(
                query_embeddings=cast(
                    list[Sequence[float]],
                    [
                        query_embedding.values,
                    ],
                ),
                n_results=limit,
                where=where,
            ),
        )

        ids = cast(
            list[list[str]],
            raw_result.get(
                "ids",
                [],
            ),
        )

        documents = cast(
            list[list[str]],
            raw_result.get(
                "documents",
                [],
            ),
        )

        metadatas = cast(
            list[list[dict[str, Any] | None]],
            raw_result.get(
                "metadatas",
                [],
            ),
        )

        distances = cast(
            list[list[float]],
            raw_result.get(
                "distances",
                [],
            ),
        )

        if not ids or not documents or not metadatas or not distances:
            return []

        batch_ids = ids[0]
        batch_documents = documents[0]
        batch_metadatas = metadatas[0]
        batch_distances = distances[0]

        result_count = len(
            batch_ids,
        )

        if not (
            result_count
            == len(batch_documents)
            == len(batch_metadatas)
            == len(batch_distances)
        ):
            raise RuntimeError(
                "Inconsistent Chroma query result.",
            )

        if result_count == 0:
            return []

        return [
            self._create_search_hit(
                chunk_id=chunk_id,
                content=content,
                metadata=metadata,
                distance=distance,
            )
            for (
                chunk_id,
                content,
                metadata,
                distance,
            ) in zip(
                batch_ids,
                batch_documents,
                batch_metadatas,
                batch_distances,
                strict=True,
            )
        ]

    def get_chunk_ids_by_path(
        self,
        where: dict | None = None,
    ) -> dict[str, set[str]]:
        """Group chunk ids by the ``relative_path`` stored with them."""

        result = cast(
            dict[str, Any],
            self._collection.get(
                where=where,
                include=[
                    "metadatas",
                ],
            ),
        )

        grouped: dict[str, set[str]] = {}

        for chunk_id, metadata in zip(
            result.get("ids", []),
            result.get("metadatas") or [],
        ):
            path = str(
                (metadata or {}).get(
                    "relative_path",
                    "",
                ),
            )

            grouped.setdefault(
                path,
                set(),
            ).add(
                chunk_id,
            )

        return grouped

    def get_file_hashes(
        self,
        where: dict | None = None,
    ) -> dict[str, str]:
        """Map ``relative_path`` to the ``sha256`` stored with its chunks."""

        result = cast(
            dict[str, Any],
            self._collection.get(
                where=where,
                include=[
                    "metadatas",
                ],
            ),
        )

        hashes: dict[str, str] = {}

        for metadata in result.get("metadatas") or []:
            path = (metadata or {}).get("relative_path")
            digest = (metadata or {}).get("sha256")

            if path is None or digest is None:
                continue

            hashes[str(path)] = str(digest)

        return hashes

    def get_chunk_ids(
        self,
        where: dict | None = None,
    ) -> list[str]:
        """Return ids of chunks matching the filter."""

        result = cast(
            dict[str, Any],
            self._collection.get(
                where=where,
                include=[],
            ),
        )

        return cast(
            list[str],
            result.get(
                "ids",
                [],
            ),
        )

    def delete(
        self,
        chunk_ids: Sequence[str],
    ) -> None:
        """Delete indexed chunks."""

        if not chunk_ids:
            return

        self._collection.delete(
            ids=list(
                chunk_ids,
            ),
        )

    def clear(
        self,
    ) -> None:
        """Remove all indexed chunks."""

        self._client.delete_collection(
            self._collection.name,
        )

        self._collection = self._client.get_or_create_collection(
            name=self._collection.name,
        )

    def get_index_metadata(
        self,
    ) -> dict[str, str | int | float | bool]:
        """Return the collection metadata (empty for legacy indexes).

        Kept in the collection itself rather than a side file, so
        ``clear()`` (which recreates the collection) can never leave a
        stamp that describes vectors that no longer exist.
        """

        return dict(
            self._collection.metadata or {},
        )

    def set_index_metadata(
        self,
        metadata: dict[str, str | int | float | bool],
    ) -> None:
        """Merge ``metadata`` into the collection metadata."""

        self._collection.modify(
            metadata={
                **self.get_index_metadata(),
                **metadata,
            },
        )

    def _create_search_hit(
        self,
        chunk_id: str,
        content: str,
        metadata: dict[str, Any] | None,
        distance: float,
    ) -> SearchHit:
        """Build a search hit from persisted Chroma data."""

        if metadata is None:
            raise RuntimeError(
                "Missing metadata in Chroma query result.",
            )

        return SearchHit(
            chunk_id=chunk_id,
            content=content,
            metadata=self._build_repository_metadata(
                metadata,
            ),
            boundary=self._build_chunk_boundary(
                metadata,
            ),
            vector_score=distance,
        )

    def _build_repository_metadata(
        self,
        metadata: dict[str, Any],
    ) -> RepositoryChunkMetadata:
        """Reconstruct repository metadata."""

        return RepositoryChunkMetadata(
            relative_path=Path(
                cast(
                    str,
                    metadata["relative_path"],
                ),
            ),
            language=cast(
                str,
                metadata["language"],
            ),
            mime_type=cast(
                str,
                metadata["mime_type"],
            ),
            sha256=cast(
                str,
                metadata["sha256"],
            ),
        )

    def _build_chunk_boundary(
        self,
        metadata: dict[str, Any],
    ) -> ChunkBoundary:
        """Reconstruct chunk boundary information."""

        return ChunkBoundary(
            start_line=cast(
                int,
                metadata["start_line"],
            ),
            end_line=cast(
                int,
                metadata["end_line"],
            ),
            chunk_type=ChunkType(
                cast(
                    str,
                    metadata["chunk_type"],
                ),
            ),
        )
