# Repository Subsystem

> **Status:** Complete
> **Sprint Introduced:** Sprint 4
> **Last Updated:** Sprint 12.1
> **Reading Time:** 5 minutes
> **Audience:** Backend contributors
> **Prerequisites:** [System Overview](../system-overview.md)
> **Related ADRs:** ADR-0002, ADR-0014, ADR-0015
> **Related APIs:** `GET /repository/index`, `GET /repository/scan`, `GET /repository/summary`
> **Next Reading:** [Indexing](indexing.md)

---

## Executive Summary

The Repository subsystem constructs a structured, deterministic understanding of a software repository. It is the foundational subsystem — all repository-aware functionality depends on its output. It scans the filesystem, extracts metadata, loads documents, and produces chunks that downstream subsystems consume for indexing and retrieval.

---

## Responsibilities

- Directory traversal with ignore-rule handling
- Fast and slow metadata extraction (file type, language, size, hashing, MIME)
- Text document loading
- Language detection
- AST-aware chunking (Python) with line-based fallback for all other languages
- Deterministic chunk identifier generation

---

## Ownership Boundaries

| Owned | Not Owned |
|-------|-----------|
| Filesystem scanning | Embedding generation |
| Metadata extraction | Semantic retrieval |
| Document loading | Vector storage |
| Chunk generation | AI inference |
| Chunk ID generation | Prompt construction |
| Ignore-rule handling | Repository modification |

---

## Architecture

```mermaid
graph LR
    FS["Filesystem"] --> SCAN["RepositoryScanner"]
    SCAN --> META["MetadataExtractor"]
    META --> LOAD["DocumentLoader"]
    LOAD --> CHUNK["RepositoryChunker"]
    CHUNK --> RC["RepositoryChunk"]
    RC --> INDEX["Indexing Service"]
```

---

## Lifecycle: Repository Build

```mermaid
sequenceDiagram
    participant Caller
    participant RS as RepositoryService
    participant Scan as RepositoryScanner
    participant Meta as MetadataExtractor
    participant Load as DocumentLoader
    participant Chunk as RepositoryChunker

    Caller->>RS: build_index(root_directory)
    RS->>Scan: scan(root_directory)
    Scan-->>RS: list[RepositoryEntry]
    RS->>Meta: enrich_fast(entry) (for each)
    Meta-->>RS: enriched entry
    RS-->>Caller: RepositoryIndex(summary, entries)

    Caller->>RS: build_chunks(root_directory)
    RS->>RS: load_documents() via scan()
    RS->>Load: load(entry)
    Load-->>RS: RepositoryDocument
    RS->>Chunk: chunk(document)
    Chunk-->>RS: list[RepositoryChunk]
    RS-->>Caller: list[RepositoryChunk]
```

---

## Key Files

### RepositoryService

- **File:** `app/repository/service.py`
- **Public API:**
  - `cached_index(root_directory, *, refresh=False) -> RepositoryIndex` — `build_index`, reused while the tree is unchanged (see [Scan cache](#scan-cache))
  - `fingerprint(root_directory) -> str` — hash of the tree's paths, sizes and modification times
  - `build_index(root_directory) -> RepositoryIndex` — scan + fast enrich + summary
  - `scan(root_directory) -> list[RepositoryEntry]` — convenience wrapper
  - `summary(root_directory) -> RepositorySummary` — convenience wrapper
  - `load_documents(root_directory) -> list[RepositoryDocument]`
  - `build_chunks(root_directory) -> list[RepositoryChunk]`
  - `build_manifest(root_directory) -> RepositoryManifest`

### RepositoryScanner

- **File:** `app/repository/scanner.py`
- Traverses directory tree, applies ignore rules, returns `RepositoryEntry` objects

### RepositoryMetadataExtractor

- **File:** `app/repository/metadata.py`
- `enrich_fast(entry)` — size, MIME, language detection, text file flag
- `enrich(entry)` — slower metadata (SHA-256)
- `enrich_slow(entry)` — additional analysis

### RepositoryDocumentLoader

- **File:** `app/repository/documents.py`
- Reads text file content, returns `RepositoryDocument` with line count

### RepositoryChunker

- **File:** `app/repository/chunking.py`
- Routes to language-specific algorithm or line-based default
- Python AST chunking via `PythonAstChunkAlgorithm`
- Supports `register_algorithm(language, algorithm)` for extension

---

### Scan cache

`GET /repository/index`, `/repository/summary` and `/repository/scan` go through `cached_index`, so the Dashboard does not rescan a folder on every visit.

- **Key:** the resolved root (`Path.resolve()`), so two spellings of one folder share an entry.
- **Freshness:** every call first takes the tree's `fingerprint`: a SHA-256 over each scanned entry's relative path, directory flag, size and `st_mtime_ns`, sorted. It walks the tree and stats each entry but reads no file contents. The cached index is returned while the fingerprint matches; any added, removed, resized or touched file (or directory) rebuilds it with `build_index`.
- **Forced rescan:** `refresh=True` (the `refresh=true` query on `/repository/index` and `/repository/summary`, sent by the Dashboard's "Rescan") rebuilds even when the fingerprint matches, and stores the result.
- **Lifetime:** the cache is a dictionary on the `RepositoryService` instance, guarded by a lock. `get_repository_service()` is cached (`lru_cache(maxsize=1)`), so entries last until the backend restarts; nothing is written to disk and there is no size limit (one entry per root asked about).

The frontend keeps TanStack Query's copy under `["repository", "index", root]`; "Rescan" replaces that copy with the refreshed result.

---

## Invariants

> [!IMPORTANT]

1. Scanning is **stateless** — the scanner computes results fresh each call. Only `cached_index` keeps a result, and only while the tree's fingerprint is unchanged.
2. Chunk identifiers are **deterministic** — content-addressed via SHA-256.
3. No semantic understanding leaves this subsystem raw. Downstream subsystems consume `RepositoryChunk` only.
4. Metadata extraction has two paths: `enrich_fast` (for `build_index`) and `enrich` (for indexing). They serve different consumers.

---

## Extension Points

| Point | Mechanism | Example |
|-------|-----------|---------|
| Language chunking | `RepositoryChunker.register_algorithm()` | Adding Rust AST chunking |
| Metadata enrichment | Implement additional extractor methods | Custom file-type analysis |
| Ignore rules | Extend `RepositoryScanner` ignore logic | Additional ignore patterns |

> [!TIP] To add a new language: implement `ChunkAlgorithm`, register it via `register_algorithm(language, algorithm)`. No other subsystem changes are required.

---

## Why This Design

Repository understanding is separated from indexing and retrieval so that each subsystem can evolve independently. `build_index()` produces summary metadata quickly (fast path), while `index_repository()` (in Indexing) performs the full slow-path enrichment. This separation means the repository index endpoint is fast even if indexing hasn't completed.

The chunking registry pattern was chosen over a single algorithm to support incremental language addition without modifying the chunker core.

---

## Known Limitations

- `build_index()` and `IndexingService.index_repository()` each scan the filesystem independently. They do not share scan results. See [ADR-0014](../../adr/adr-0014-repository-scan-ownership.md).
- Line-based chunking may produce semantically suboptimal boundaries for languages other than Python.

---

## Related Documents

| Document | Link |
|----------|------|
| System Overview | [../system-overview.md](../system-overview.md) |
| Indexing | [indexing.md](indexing.md) |
| Project Management | [project-management.md](project-management.md) |
| ADR-0002 | [../../adr/adr-0002-repository-ownership.md](../../adr/adr-0002-repository-ownership.md) |
| ADR-0014 | [../../adr/adr-0014-repository-scan-ownership.md](../../adr/adr-0014-repository-scan-ownership.md) |
| ADR-0015 | [../../adr/adr-0015-chunking-strategy.md](../../adr/adr-0015-chunking-strategy.md) |
