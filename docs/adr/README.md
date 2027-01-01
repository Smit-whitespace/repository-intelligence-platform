# Architecture Decision Records

> **Status:** Complete
> **Sprint Introduced:** Sprint 4
> **Last Updated:** Sprint 20
> **Reading Time:** Varies per ADR
> **Prerequisites:** [Architecture Overview](../architecture/system-overview.md)

---

## Executive Summary

Architecture Decision Records document every significant architectural decision made during the project. Each ADR explains the context, decision, consequences, and alternatives considered. They serve as the permanent record of why the architecture looks the way it does.

## Index

| ID | Title | Status | Sprint |
|----|-------|--------|--------|
| 0001 | [Offline-First Architecture](adr-0001-offline-first.md) | Adopted | 4 |
| 0002 | [Repository Ownership](adr-0002-repository-ownership.md) | Adopted | 4 |
| 0003 | [Indexing Ownership](adr-0003-indexing-ownership.md) | Adopted | 4 |
| 0004 | [Retrieval Boundaries](adr-0004-retrieval-boundaries.md) | Adopted | 5 |
| 0005 | [Dependency Injection Conventions](adr-0005-dependency-injection.md) | Adopted | 9 |
| 0006 | [ChromaVectorStore Ownership](adr-0006-chromadb-vector-store.md) | Adopted | 4 |
| 0007 | [Context Assembly](adr-0007-context-assembly.md) | Adopted | 6 |
| 0008 | [Search Projection](adr-0008-search-projection.md) | Adopted | 5 |
| 0009 | [ProjectInitializationService](adr-0009-project-initialization-service.md) | Adopted | 12.1 |
| 0010 | [Filesystem Persistence](adr-0010-filesystem-persistence.md) | Adopted | 4 |
| 0011 | [Repository Lifecycle](adr-0011-repository-lifecycle.md) | Adopted | 12.1 |
| 0012 | [Repository-Aware Chat Pipeline](adr-0012-repository-aware-chat.md) | Adopted | 6 |
| 0013 | [Initialization Orchestration](adr-0013-initialization-orchestration.md) | Adopted | 12.1 |
| 0014 | [Repository Scan Ownership](adr-0014-repository-scan-ownership.md) | Adopted | 12.1 |
| 0015 | [Chunking Strategy](adr-0015-chunking-strategy.md) | Adopted | 4 |
| 0016 | [Embedding Model Selection](adr-0016-embedding-model-selection.md) | Adopted | 5 |
| 0017 | [Prompt Construction Strategy](adr-0017-prompt-construction.md) | Adopted | 6 |
| 0018 | [Opt-In Hosted Model Providers](adr-0018-hosted-model-providers.md) | Adopted (amends 0001) | V1 |
| 0019 | [Signed State in Project Storage](adr-0019-signed-project-state.md) | Adopted | V1 |
| 0020 | [Local API Token](adr-0020-local-api-token.md) | Adopted | V1 |
| 0021 | [`.rip` Storage and `RIP_` Settings](adr-0021-rip-storage-and-settings-names.md) | Adopted (amends 0010, 0018-0020) | 14 |
| 0022 | [Index Freshness](adr-0022-index-freshness.md) | Adopted | 15 |
| 0023 | [AI Code Checks Before Commit](adr-0023-ai-code-checks.md) | Adopted; amended by 0026 | 16 |
| 0024 | [Line-Level Citations](adr-0024-line-citations.md) | Adopted | 18 |
| 0025 | [Model Review of Staged Changes](adr-0025-model-review.md) | Adopted | 19 |
| 0026 | [Code Graph, Import Rules and Keys](adr-0026-code-graph.md) | Adopted (amends 0023) | 20 |

## Template

See [adr-template.md](adr-template.md) for the ADR format.

## Related Documents

| Document | Link |
|----------|------|
| Architecture Evolution | [architecture/evolution.md](../architecture/evolution.md) |
| Development Guides | [development/](../development/README.md) |
