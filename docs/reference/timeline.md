# Project Timeline

> **Status:** Complete
> **Last Updated:** Sprint 20
> **Reading Time:** 3 minutes
> **Audience:** All contributors

---

## Executive Summary

Architectural evolution of Repository Intelligence Platform, organized by sprint. Each sprint delivered a vertical slice of capability while preserving subsystem boundaries.

---

## Timeline

```mermaid
gantt
    title Sprint Timeline
    dateFormat  YYYY-MM-DD
    axisFormat  Sprint

    section Foundation
    Sprint 4 :s4, 2026-05-01, 14d
    Sprint 5 :s5, after s4, 14d
    Sprint 6 :s6, after s5, 14d

    section Stabilization
    Sprint 8 :s8, after s6, 14d
    Sprint 9 :s9, after s8, 14d

    section Integration
    Sprint 12.1 :s121, after s9, 14d
    Sprint 12.2 :s122, after s121, 14d

    section Persistence
    Sprint 13 :s13, after s122, 14d
```

## Sprint Detail

### Sprint 3 (Pre-Foundation)

*Initial project scaffolding. No documentation preserved in current hierarchy.*

### Sprint 4 — Repository Indexing

**Objective:** Establish core repository understanding and deterministic chunking.

**Delivered:**
- Repository subsystem (scanner, metadata extractor, document loader, chunker)
- AST-aware Python chunking with line-based fallback
- Deterministic chunk identifiers (SHA-256)
- ChromaDB vector store adapter
- Indexing subsystem (embedding, vector persistence)
- `EmbeddingProvider` and `VectorStore` interfaces
- `ProjectService` (project lifecycle)
- Documentation set (Docs 0–5 in Info docs/)

**Key ADRs:** 0001, 0002, 0003, 0006, 0010, 0015

### Sprint 5 — Retrieval

**Objective:** Introduce semantic search over indexed repository content.

**Delivered:**
- Retrieval subsystem (`RetrievalService`)
- `SearchQuery`, `SearchHit`, `SearchResult`, `SearchResponse`
- Repository indexer and indexing orchestration
- Retrieval decoupled from indexing

**Key ADRs:** 0004, 0008, 0016

### Sprint 6 — Chat

**Objective:** Introduce repository-aware conversational AI.

**Delivered:**
- Chat subsystem (`ChatService`)
- Context assembly (`DefaultContextAssembly`)
- `ChatPrompt`, `ChatMessage`, `ChatRole` models
- `ChatProvider` interface with Ollama implementation
- Chat API endpoints

**Key ADRs:** 0007, 0012, 0017

### Sprint 8 — Rollback

**Objective:** Safe editing with snapshot-based rollback.

**Delivered:**
- Editing subsystem (`EditingService`)
- `ChangeApplier` for safe file modification
- `SnapshotStore` for pre-edit state capture
- Rollback capability
- Editing API endpoints

### Sprint 9 — Stabilization

**Objective:** Cross-subsystem stabilization and boundary hardening.

**Delivered:**
- Centralized dependency injection in `providers.py`
- Subsystem boundary enforcement
- Validation gates established (Ruff + MyPy + Pytest)
- Public interfaces frozen for V1

**Key ADRs:** 0005

### Sprint 12.1 — ProjectInitializationService

**Objective:** Automate project initialization on open.

**Delivered:**
- `ProjectInitializationService` orchestration layer
- `open_project()` calls `ProjectService` → `RepositoryService.build_index()` → `IndexingService.index_repository()`
- Provider functions for `DocumentLoader`, `Chunker`, `RepositoryIndexer`, `IndexingService`
- API endpoint updated to use orchestration service
- Documentation system restructured (current hierarchy)

**Key ADRs:** 0009, 0011, 0013, 0014

### Sprint 12.2 — Repository-Aware Answer Quality

**Objective:** Improve the quality of repository-aware chat responses without architectural changes.

**Delivered:**
- Retrieval precision improvements (deduplication, heuristic score normalization)
- Context assembly enhancements (similarity filtering, token budget, grounding, no-context path)
- Standalone evaluation suite (`backend/eval/`) with 20 golden benchmarks

**See:** [Sprint 12.2 freeze report](../sprints/sprint-12.2.md)

### Sprint 13 — CWD-Independent Project Persistence

**Objective:** Make persistence identity derive from the opened project root, never from the process working directory.

**Delivered:**
- `VectorStoreResolver` (`ProjectChromaStoreResolver`) — per-project vector store resolution at `<project root>/.local_openclaw/index/chroma`
- Canonical project storage layout (`app/core/storage/locations.py`)
- Project-scoped retrieval (unscoped/unindexed queries return no results)
- Per-project snapshot stores; repository-root validation in editing
- Windows file-handle release for Chroma clients (`close()`, `close_all()`)
- Runtime CWD-independence verification (same store from repo-root and `backend/` CWD)

**Key ADRs:** 0010 (refinement)

**See:** [Sprint 13 freeze report](../sprints/sprint-13.md)

---

### Sprint 14 — Response Quality (v1.1.0)

**Objective:** Make chat answers explain how the code works, without inventing names, and measure every change.

**Delivered:**
- Answer evaluation (`python -m eval.answers`) with tuning and held-out questions
- "Explain the flow" instruction and 4,000-token context: held-out answer coverage 31% → 43%
- Output cap and working timeout for Ollama answers
- `.rip` / `RIP_` replacing `.local_openclaw` / `LOC_`, with automatic migration

**Key ADRs:** 0021

**See:** [Sprint 14 freeze report](../sprints/sprint-14.md)

---

### Sprint 15 — Index Freshness (v1.2.0)

**Objective:** Make every answer and semantic search reflect the files as they are now.

**Delivered:**
- Changed files updated before chat, semantic search, edit planning and MCP `search_semantic`, up to `RIP_INDEXING_REFRESH_SECONDS` (default 15), the rest in the background
- A note on answers that could not include every changed file; the real index state on the Dashboard
- On a deliberately stale index, held-out coverage 53.9% / 56.7% → 65.6% / 65.0%; 0.12 s when nothing changed

**Key ADRs:** 0022

**See:** [Sprint 15 freeze report](../sprints/sprint-15.md)

---

### Sprint 16 — AI Code Checks Before Commit (v1.3.0)

**Objective:** A neutral check of staged changes before commit, for problems AI coding tools introduce.

**Delivered:**
- `rip review --staged`: nine pattern checks for secrets carried into tests and example files, weakened tests, and silenced or swallowed errors
- An optional pre-commit hook that always blocks a staged secret file and fails open when RIP can't run
- RIP installable as a `rip` command
- Measured: 50/50 planted problems caught, 0.049 false alarms per commit on this repository, 0 on 119 external AI-written pull requests

**Key ADRs:** 0023

**See:** [Sprint 16 freeze report](../sprints/sprint-16.md)

---

### Sprint 17 — UI Redesign (v1.4.0)

**Objective:** A shell for the features ahead, real themes, and every screen moved onto it.

**Delivered:**
- Icon rail, top bar with a project switcher, and a read-only code panel that opens a file at a line, with "Open in editor"
- Workbench dark (default) and light, Paper and Instrument themes, plus System, with every text pair at WCAG AA
- A shared component kit; the Dashboard absorbs the repository statistics; Settings gains MCP commands and Accuracy
- A guard test against hard-coded colours: 207 in components before, 0 after

**See:** [Sprint 17 freeze report](../sprints/sprint-17.md)

---

### Sprint 18 — Line-Level Citations (v1.5.0)

**Objective:** Let a reader check any claim in an answer in one click, and say plainly when RIP cannot.

**Delivered:**
- Answers cite labelled excerpts of at most 12 lines; RIP checks each citation against the file, and a sentence without a valid one is marked unverified
- The MCP tool `answer_question`; chat citations that open the code panel on the range
- A strict coverage criterion that was missed, reported in the freeze report

**Key ADRs:** 0024

**See:** [Sprint 18 freeze report](../sprints/sprint-18.md)

---

### Sprint 19 — Model-Based Neutral Review (v1.5.0)

**Objective:** A second reader that saw only the staged code, with each line cited or marked unverified.

**Delivered:**
- `rip review --staged --ask-model [--all]`, the MCP tool `review_staged_changes` and a Review page: the model describes the change, names possible problems and checks each in a second look
- A review model setting that stays on this machine unless chosen
- Measured on `qwen3:8b`: "what changed" names the bug in 17 of 24 held-out buggy changes, but 38% of sampled lines are correct and 11 of 24 fine changes show a possible problem, so possible problems are hidden by default; `qwen3:14b` was stopped after 14 of 48 held-out changes and not judged

**Key ADRs:** 0025

**See:** [Sprint 19 freeze report](../sprints/sprint-19.md)

---

### Sprint 20 — Code Graph, Import Rules and Keys (v1.6.0)

**Objective:** Before the commit, know what a change may have broken and whether it broke a rule.

**Delivered:**
- A graph of what uses what in Python and TypeScript, measured against mypy and the TypeScript compiler
- `rip review --staged --impact`, the same list on the Review page and in MCP, the Graph tab, and the MCP tools `file_graph` and `find_usages`
- Import rules in `rip-rules.toml` (RIP-B1 to B3, `rip boundaries`), keys in ordinary files (RIP-S4), and names that were removed but are still imported (RIP-G1)
- A staged secret file blocks the commit whatever else fails, and RIP no longer runs a `git.exe` that lies in the repository
- Not built: code from the graph in chat answers, because its early test failed

**Key ADRs:** 0026

**See:** [Sprint 20 report](../sprints/sprint-20.md)

---

## Next Sprints

See [Roadmap](../roadmap/) for planned sprints.

---

## Related Documents

| Document | Link |
|----------|------|
| Architecture Evolution | [../architecture/evolution.md](../architecture/evolution.md) |
| Roadmap | [../roadmap/](../roadmap/) |
| Sprint 12.1 | [../sprints/sprint-12.1.md](../sprints/sprint-12.1.md) |
| Sprint 12.2 | [../sprints/sprint-12.2.md](../sprints/sprint-12.2.md) |
| Sprint 13 | [../sprints/sprint-13.md](../sprints/sprint-13.md) |
| Sprint 14 | [../sprints/sprint-14.md](../sprints/sprint-14.md) |
| Sprint 15 | [../sprints/sprint-15.md](../sprints/sprint-15.md) |
| Sprint 16 | [../sprints/sprint-16.md](../sprints/sprint-16.md) |
| Sprint 17 | [../sprints/sprint-17.md](../sprints/sprint-17.md) |
| Sprint 18 | [../sprints/sprint-18.md](../sprints/sprint-18.md) |
| Sprint 19 | [../sprints/sprint-19.md](../sprints/sprint-19.md) |
| Sprint 20 | [../sprints/sprint-20.md](../sprints/sprint-20.md) |
| ADR Index | [../adr/](../adr/README.md) |
