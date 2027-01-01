# Architecture Evolution

> **Status:** Complete
> **Sprint Introduced:** Sprint 12.1
> **Last Updated:** Sprint 20
> **Reading Time:** 3 minutes
> **Audience:** All contributors
> **Prerequisites:** [System Overview](system-overview.md)

---

## Executive Summary

This document traces how the architecture evolved across major milestones. Each milestone describes what was introduced, why, and what constraints were placed on future work.

---

## Sprint 4 — Repository Indexing

**Objective:** Establish core repository understanding and deterministic chunking.

**Introduced:**
- Repository subsystem (scanner, metadata extractor, document loader, chunker)
- AST-aware Python chunking with line-based fallback
- Deterministic chunk identifiers (SHA-256 content-addressed)
- `RepositoryChunk` domain model

**Key Decisions:**
- Repository understanding is the foundational subsystem
- Chunking is language-agnostic by default, language-specific via registration
- No semantic understanding leaves this subsystem raw

**See:** [ADR-0002 Repository Ownership](../adr/adr-0002-repository-ownership.md), [ADR-0015 Chunking Strategy](../adr/adr-0015-chunking-strategy.md)

---

## Sprint 5 — Retrieval

**Objective:** Introduce semantic search over indexed repository content.

**Introduced:**
- Indexing subsystem (embedding generation, `IndexedChunk`)
- Retrieval subsystem (`SearchQuery`, `SearchHit`, `SearchResponse`)
- `EmbeddingProvider` interface
- `VectorStore` interface
- ChromaDB adapter
- `RepositoryIndexer` class

**Key Decisions:**
- Retrieval is independent of indexing
- `SearchHit` is a projection, separate from `IndexedChunk`
- Embedding provider and vector store are abstract interfaces

**See:** [ADR-0003 Indexing Ownership](../adr/adr-0003-indexing-ownership.md), [ADR-0004 Retrieval Boundaries](../adr/adr-0004-retrieval-boundaries.md), [ADR-0006 ChromaVectorStore](../adr/adr-0006-chromadb-vector-store.md), [ADR-0008 Search Projection](../adr/adr-0008-search-projection.md)

---

## Sprint 6 — Chat and Context Assembly

**Objective:** Introduce repository-aware conversational AI.

**Introduced:**
- `ChatService` (retrieval + context assembly + LLM)
- `DefaultContextAssembly` (builds prompts from retrieved context)
- `ChatPrompt` model
- `ChatProvider` interface
- `OllamaChatProvider` implementation

**Key Decisions:**
- Chat never indexes — it only retrieves
- Context assembly is a separate interface from chat
- Prompt construction is owned by context assembly, not chat

**See:** [ADR-0012 Repository-aware Chat Pipeline](../adr/adr-0012-repository-aware-chat.md), [ADR-0017 Prompt Construction Strategy](../adr/adr-0017-prompt-construction.md)

---

## Sprint 8 — Rollback

**Objective:** Provide safe editing with snapshot-based rollback.

**Introduced:**
- Editing subsystem (changeset generation, application)
- Snapshot mechanism (pre-edit file capture)
- `ChangeApplier` for safe file modification
- `SnapshotStore` for persistence

**Key Decisions:**
- Editing is the sole owner of repository modification
- All modifications are reversible via snapshots
- Editing never performs repository analysis

**See:** [ADR-0010 Filesystem Persistence](../adr/adr-0010-filesystem-persistence.md)

---

## Sprint 9 — Stabilization

**Objective:** Cross-subsystem stabilization and boundary hardening.

**Key Decisions:**
- Dependency injection centralized in `providers.py`
- Subsystem boundaries tightened
- Public interfaces frozen for V1
- Validation gates established (Ruff + MyPy + Pytest)

**See:** [ADR-0005 Dependency Injection](../adr/adr-0005-dependency-injection.md)

---

## Sprint 12.1 — ProjectInitializationService

**Objective:** Automate project initialization on open — wire repository indexing into the project lifecycle.

**Introduced:**
- `ProjectInitializationService` — orchestration layer
- `open_project()` calls `ProjectService` → `RepositoryService.build_index()` → `IndexingService.index_repository()`
- Provider functions for `RepositoryDocumentLoader`, `RepositoryChunker`, `RepositoryIndexer`, `IndexingService`

**Key Decisions:**
- Orchestration is a service, not business logic
- `build_index()` and `index_repository()` are both called — they are independent operations

**See:** [ADR-0009 ProjectInitializationService](../adr/adr-0009-project-initialization-service.md), [ADR-0011 Repository Lifecycle](../adr/adr-0011-repository-lifecycle.md), [ADR-0013 Initialization Orchestration](../adr/adr-0013-initialization-orchestration.md), [ADR-0014 Repository Scan Ownership](../adr/adr-0014-repository-scan-ownership.md)

---

## Sprint 12.2 — Repository-Aware Answer Quality

**Objective:** Improve the quality of repository-aware chat responses through retrieval precision, context assembly structure, prompt grounding, and a repeatable evaluation framework — with no architectural changes.

**Introduced:**
- `RetrievalService.search()` deduplication and heuristic score normalization (`1 / (1 + distance)`)
- `DefaultContextAssembly` similarity filtering, content deduplication, file-grouped ordering, token budget (`tiktoken`), grounding instructions, no-context path
- Standalone evaluation suite (`backend/eval/`): `RetrievalEvaluator`, metrics (precision, recall, F1, MRR), 20 golden benchmarks

**Key Decisions:**
- `similarity_score` is a heuristic ranking score, not calibrated cosine similarity
- Evaluation stays out of the application wiring (not in CI)

**See:** [Sprint 12.2 freeze report](../sprints/sprint-12.2.md)

---

## Sprint 13 — CWD-Independent Project Persistence

**Objective:** Make persistence identity derive from the opened project root, never from the backend process working directory.

**Introduced:**
- `VectorStoreResolver` (`app/indexing/store_resolver.py`) — resolves the per-project vector store from `Project.root_directory`
- Canonical project-local layout helpers (`app/core/storage/locations.py`): `<project root>/.local_openclaw/` with `project.json`, `index/chroma/`, `snapshots/`
- Project-scoped retrieval: queries without a root directory, or for unindexed projects, return no results
- Per-project snapshot stores via `EditingService` factory; repository-root validation before any storage is created
- `ChromaVectorStore.close()` / `ProjectChromaStoreResolver.close_all()` — Windows file-handle release
- `ChromaSettings` reduced to `collection_name`; the persist directory is intentionally non-configurable

**Key Decisions:**
- Persistence identity comes from the opened project, not the process CWD
- `.local_openclaw` / `LOC_` remain as internal compatibility identifiers (public identity is RIP)
- The historical `.repository-intelligence-platform/index/chroma` store is not the current index and was not migrated, rewritten, merged, or deleted

**Runtime verification:** backend started from the repository root **and** from `backend/` both resolve `<project root>/.local_openclaw/index/chroma` (288 files, 1431 chunks, repository-aware chat verified in both runs).

**See:** [ADR-0010 refinement](../adr/adr-0010-filesystem-persistence.md), [Sprint 13 freeze report](../sprints/sprint-13.md)

---

## Sprint 14 — Response Quality

**Objective:** Make chat answers explain how the code works, without inventing names, and measure every change.

**Introduced:**
- `python -m eval.answers` (`backend/eval/answer_quality.py`): answer coverage, invented names, refusals
- A measured "explain the flow" instruction and a 4,000-token context in `DefaultContextAssembly`
- A 4,096-token output cap with a visible note, and a timeout that applies, in `OllamaChatProvider`
- `.rip` storage and the `RIP_` settings prefix, with `.local_openclaw` moved automatically and `LOC_` still read

**Key Decisions:**
- A prompt change ships only if it beats run-to-run noise, invents and refuses no more, and holds on held-out questions
- The last Local OpenClaw identifiers are replaced, without losing existing data ([ADR-0021](../adr/adr-0021-rip-storage-and-settings-names.md))

**See:** [Sprint 14 freeze report](../sprints/sprint-14.md), [Measuring Answer Quality](backend/chat.md#measuring-answer-quality)

---

## Sprint 15 — Index Freshness

**Objective:** Make every answer and semantic search reflect the files as they are now.

**Introduced:**
- `IndexFreshness` (`backend/app/indexing/freshness.py`): change detection by content hash with a cache, `refresh` and `status`, one background update per project
- `IndexingService.update_files`: updates only the given files, up to a deadline, under the existing index lock
- Freshness at every semantic entry point (chat, semantic search, edit planning, MCP `search_semantic`), with a test that finds them by dependency
- Named chat stream events (`index-progress`, `index`, `error`) and `GET /workspace/index-status`

**Key Decisions:**
- Update first at each entry point, up to a time limit; ChatService and RetrievalService still never index ([ADR-0022](../adr/adr-0022-index-freshness.md))

**See:** [Sprint 15 freeze report](../sprints/sprint-15.md)

---

## Sprint 16 — AI Code Checks Before Commit

**Objective:** Catch problems AI coding tools introduce, in staged changes, before a commit.

**Introduced:**
- `app/review`: a safe git reader, a diff parser, nine pattern checks, acceptance notes, and a masked, escaped report
- `app/cli.py`: the `rip` command, installed as an isolated tool
- A pre-commit hook that runs RIP isolated from the project and fails open when RIP can't run
- `app/core/security/secret_files.py`: the secret-file rule shared by workspace tools and review

**Key Decisions:**
- AI-specific checks only, by patterns on the staged diff, never reading secret files; findings are accepted with a visible note ([ADR-0023](../adr/adr-0023-ai-code-checks.md))

**See:** [Sprint 16 freeze report](../sprints/sprint-16.md), [Review](backend/review.md)

---

## Sprint 17 — UI Redesign

**Objective:** Build the shell the next sprints plug into, give RIP real themes, and move every screen onto it.

**Introduced:**
- An app shell: icon rail, top bar with a project switcher over recent projects, and a read-only Monaco code panel that opens a file at a line, with "Open in editor"
- Colour and font tokens for four themes plus System, every text pair at WCAG AA, and a guard test that fails on colour literals in components
- A shared component kit; Chat, Editing, Projects, Dashboard and Settings rebuilt on it; the Repository page folded into the Dashboard
- Backend: a repository scan cached until the tree changes, `GET /system/eval-runs` (eval runs saved to `.eval-runs/`), and `GET /system/mcp-connection`

**Key Decisions:**
- Tokens replace Tailwind's palette, fonts come from system stacks, and Monaco loads only its editor worker, lazily ([design](../superpowers/specs/2026-12-03-ui-redesign-design.md))

**See:** [Sprint 17 freeze report](../sprints/sprint-17.md), [Frontend overview](frontend/overview.md)

---

## Sprint 18 — Line-Level Citations

**Objective:** Let a reader check any claim in an answer in one click, and say plainly when RIP cannot.

**Introduced:**
- `app/citations`: splitting retrieved code into labelled excerpts of at most 12 lines, splitting an answer into claims, and checking each cited label against the file as it is now
- `citations` on the chat response, a `citations` stream event, and the MCP tool `answer_question`
- Chat citations in the app: buttons that open the code panel on the cited range, an "unverified" mark, and the list of code the model was shown when most claims are unverified
- An Ollama context window chosen per request, and a guard that stops a repeating answer
- A held-out set of 40 questions, `python -m eval.citations` for the support sample, and rendered checks of the code panel's states in Chrome (Playwright, development only)

**Key Decisions:**
- Cite by label (`[E7]`), keep the path and lines in RIP, compare the cited lines rather than the whole file, and say "cited", never "verified" ([ADR-0024](../adr/adr-0024-line-citations.md))

**See:** [Sprint 18 freeze report](../sprints/sprint-18.md), [Chat](backend/chat.md)

---

## Sprint 19 — Model-Based Neutral Review

**Objective:** Give the developer a second reader that saw only the staged code, with every line cited or marked unverified, and say plainly how often it is wrong.

**Introduced:**
- `app/review/opinion`: the staged change as masked, labelled excerpts in parts; a first look per part that describes the change and names possible problems; a second look per problem; citations judged at the end
- `rip review --staged --ask-model [--all]`, the MCP tool `review_staged_changes`, `GET /review/staged/stream` and a Review page
- A model setting of its own for review (capability `review`, task `review.staged`) that stays on this machine unless chosen; local model servers are never reached through a proxy
- `python -m eval.review.opinion` with tuning, held-out, planted and external sets, judged by Claude on samples that hide the model and set

**Key Decisions:**
- Describe first, then show only problems that survive a second look, hidden by default for every model because two exit criteria were missed on `qwen3:8b` ([ADR-0025](../adr/adr-0025-model-review.md))

**See:** [Sprint 19 freeze report](../sprints/sprint-19.md), [Review](backend/review.md)

---

## Sprint 20 — Code Graph, Import Rules and Keys

**Objective:** Show before the commit what a change may have broken, and let a program check the import rules.

**Introduced:**
- `app/graph`: readers for Python (`ast`) and TypeScript and JavaScript (`tree-sitter`), an import resolver, and a graph of what uses what, built on request and never saved
- `rip-rules.toml` with the checks RIP-B1 to B3, and `rip boundaries`, which also runs in CI
- RIP-S4 for keys of a known shape in every text file, and the warning RIP-G1 for something removed but still imported
- `rip review --staged --impact`, also on the Review page and in the MCP tool `review_staged_changes`
- The Graph tab in the code panel, `GET /workspace/graph`, and the MCP tools `file_graph` and `find_usages`
- A staged secret file blocks whatever fails later, and a check that fails is reported as "Did not run"
- `python -m eval.graph`, which compares the graph with mypy and the TypeScript compiler

**Key Decisions:**
- A wrong use is worse than a missed one, so a list of uses always says that it may be incomplete
- The hook may parse code, for the import rules and removed names only ([ADR-0026](../adr/adr-0026-code-graph.md), which amends ADR-0023)
- Used code is not added to chat answers: an early test did not reach the limit set for it

**See:** [Sprint 20 report](../sprints/sprint-20.md), [Code Graph](backend/graph.md), [Review](backend/review.md)

---

## Related Documents

| Document | Link |
|----------|------|
| System Overview | [system-overview.md](system-overview.md) |
| Roadmap | [roadmap/](../roadmap/) |
| Sprint 12.1 | [sprints/sprint-12.1.md](../sprints/sprint-12.1.md) |
| Sprint 12.2 | [sprints/sprint-12.2.md](../sprints/sprint-12.2.md) |
| Sprint 13 | [sprints/sprint-13.md](../sprints/sprint-13.md) |
| Sprint 14 | [sprints/sprint-14.md](../sprints/sprint-14.md) |
| Sprint 15 | [sprints/sprint-15.md](../sprints/sprint-15.md) |
| Sprint 16 | [sprints/sprint-16.md](../sprints/sprint-16.md) |
| Sprint 17 | [sprints/sprint-17.md](../sprints/sprint-17.md) |
| Sprint 18 | [sprints/sprint-18.md](../sprints/sprint-18.md) |
| Sprint 19 | [sprints/sprint-19.md](../sprints/sprint-19.md) |
| Sprint 20 | [sprints/sprint-20.md](../sprints/sprint-20.md) |
