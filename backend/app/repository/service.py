"""Repository service."""

import hashlib
import threading
from pathlib import Path

from app.repository.manifest import RepositoryManifestBuilder
from app.repository.metadata import RepositoryMetadataExtractor
from app.repository.models import (
    RepositoryEntry,
    RepositoryIndex,
    RepositoryManifest,
    RepositorySummary,
    RepositoryDocument,
)
from app.repository.scanner import RepositoryScanner
from app.repository.documents import RepositoryDocumentLoader
from app.repository.chunking import RepositoryChunker
from app.repository.models import RepositoryChunk


class RepositoryService:
    """Repository service."""

    def __init__(
        self,
        scanner: RepositoryScanner,
        metadata_extractor: RepositoryMetadataExtractor,
    ) -> None:
        """Initialize repository service."""

        self._scanner = scanner
        self._metadata_extractor = metadata_extractor
        self._manifest_builder = RepositoryManifestBuilder()
        self._document_loader = RepositoryDocumentLoader()
        self._chunker = RepositoryChunker()
        self._index_cache: dict[
            Path,
            tuple[str, RepositoryIndex],
        ] = {}
        self._index_cache_lock = threading.Lock()

    def fingerprint(
        self,
        root_directory: Path,
    ) -> str:
        """Hash the tree's paths, sizes and mtimes without reading contents."""

        parts: list[tuple[str, bool, int, int]] = []

        for entry in self._scanner.scan(
            root_directory,
        ):
            stat = entry.absolute_path.stat()

            parts.append(
                (
                    entry.relative_path.as_posix(),
                    entry.is_directory,
                    stat.st_size,
                    stat.st_mtime_ns,
                )
            )

        parts.sort()

        return hashlib.sha256(
            repr(parts).encode("utf-8"),
        ).hexdigest()

    def cached_index(
        self,
        root_directory: Path,
        *,
        refresh: bool = False,
    ) -> RepositoryIndex:
        """Return the index, rebuilding it only when the tree changed."""

        key = root_directory.resolve()
        fingerprint = self.fingerprint(
            root_directory,
        )

        if not refresh:
            with self._index_cache_lock:
                cached = self._index_cache.get(
                    key,
                )

            if cached is not None and cached[0] == fingerprint:
                return cached[1]

        index = self.build_index(
            root_directory,
        )

        with self._index_cache_lock:
            self._index_cache[key] = (
                fingerprint,
                index,
            )

        return index

    def build_index(
        self,
        root_directory: Path,
    ) -> RepositoryIndex:
        """Build repository index."""

        entries = [
            self._metadata_extractor.enrich_fast(
                entry,
            )
            for entry in self._scanner.scan(
                root_directory,
            )
        ]

        return RepositoryIndex(
            summary=RepositorySummary(
                files=sum(
                    not entry.is_directory
                    for entry in entries
                ),
                directories=sum(
                    entry.is_directory
                    for entry in entries
                ),
                total_size_bytes=sum(
                    entry.size_bytes or 0
                    for entry in entries
                    if not entry.is_directory
                ),
            ),
            entries=entries,
        )

    def build_manifest(
        self,
        root_directory: Path,
    ) -> RepositoryManifest:
        """Build repository manifest."""

        index = self.build_index(
            root_directory,
        )

        for entry in index.entries:
            self._metadata_extractor.enrich_slow(
                entry,
            )

        return self._manifest_builder.build(
            index.entries,
        )

    def scan(
        self,
        root_directory: Path,
    ) -> list[RepositoryEntry]:
        """Return repository entries."""

        return self.build_index(
            root_directory,
        ).entries

    def summary(
        self,
        root_directory: Path,
    ) -> RepositorySummary:
        """Return repository summary."""

        return self.build_index(
            root_directory,
        ).summary
    
    def load_documents(
        self,
        root_directory: Path,
    ) -> list[RepositoryDocument]:
        """Load repository documents."""

        documents = []

        for entry in self.scan(
            root_directory,
        ):
            if (
                entry.is_directory
                or not entry.is_text_file
            ):
                continue

            documents.append(
                self._document_loader.load(
                    entry,
                )
            )

        return documents
    
    def build_chunks(
        self,
        root_directory: Path,
    ) -> list[RepositoryChunk]:
        """Build repository chunks."""

        chunks: list[RepositoryChunk] = []

        for document in self.load_documents(
            root_directory,
        ):
            chunks.extend(
                self._chunker.chunk(
                    document,
                )
            )

        return chunks