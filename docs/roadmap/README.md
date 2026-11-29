# Roadmap

> **Status:** Living document — updated each sprint.

## Purpose

Documents what has shipped and the forward plan.

## Releases

- **v1.2.0** (2026-11-28) — Sprint 15. Answers and semantic search reflect the files as they are now: chat, semantic search, edit planning and MCP `search_semantic` first update the files changed since indexing, for at most `RIP_INDEXING_REFRESH_SECONDS` (default 15; `0` turns it off), finish the rest in the background and say when files could not be included. The Dashboard's Indexing tile shows the real index state. API responses gain an `index` field, the chat stream sends `index-progress`, `index` and `error` events, and `GET /api/v1/workspace/index-status` is new ([ADR-0022](../adr/adr-0022-index-freshness.md)).
- **v1.1.0** (2026-11-27) — Sprint 14. Chat answers explain how the code works (held-out answer coverage 31% → 43%, no more invented names), measured with `python -m eval.answers`; a looping model can no longer write one answer for hours. RIP's data moves from `.local_openclaw` to `.rip` automatically on first start, and settings use `RIP_` (`LOC_` still works, with a warning). If a repository's `.gitignore` lists `.local_openclaw/`, add `.rip/` ([ADR-0021](../adr/adr-0021-rip-storage-and-settings-names.md)).
- **v1.0.0** (2026-11-26) — first stable release. On top of Sprints 12.1 to 13: an API token with a one-use sign-in link, the MCP server for AI agents, search ranking measured and improved on a held-out set, screenshots, and CI on every pull request. Release steps: [release process](../development/release-process.md).

## Completed Milestones

- Sprint 12.1 — Project Initialization Service
- Sprint 12.2 — Repository-Aware Answer Quality
- Sprint 13 — CWD-Independent Project Persistence (persistence identity derives from the opened project root, never the process working directory; project-scoped retrieval; Windows file-handle cleanup; runtime-verified)
- Sprint 14 — Response Quality: answers measured and made to explain the code flow; runaway answers capped; `.local_openclaw`/`LOC_` renamed to `.rip`/`RIP_` ([freeze report](../sprints/sprint-14.md); results in [Measuring Answer Quality](../architecture/backend/chat.md#measuring-answer-quality)). Deeper explanations without a cost elsewhere are deferred: two rounds of prompt wording did not produce them.
- Sprint 15 — Index freshness: answers and semantic search update changed files first, up to a time limit ([freeze report](../sprints/sprint-15.md), [ADR-0022](../adr/adr-0022-index-freshness.md)). On a deliberately stale index, held-out coverage 53.9% / 56.7% without it, 65.6% / 65.0% with it; a check with nothing changed takes 0.12 s warm.

## In Progress

- Sprint 16 (in progress) — AI code checks before commit: `rip review --staged` and an optional git pre-commit hook check staged changes for AI-specific weakenings (secrets carried into tests and example files, tests skipped or stripped of assertions, silenced and swallowed errors), by patterns only, with no model, and a staged secret file is never read and always blocks. RIP installs as an isolated `rip` command ([Review](../architecture/backend/review.md), [ADR-0023](../adr/adr-0023-ai-code-checks.md)). Measured 2026-11-29: 50 planted cases, recall 1.000, 0 false alarms on 12 clean cases; this repository's history, 122 commits, 0.049 false alarms per commit, median 0.0015 s and slowest 0.089 s; 119 AI-written pull-request diffs from 24 external repositories, 0.000 false alarms per diff, median 0.0012 s and slowest 0.027 s. Not measured on real tokens: RIP-S1 and RIP-S2. Not frozen until release.

## Planned Milestones

The direction and its reasons: [RIP Direction](../superpowers/specs/2026-11-28-rip-direction-design.md) (approved 2026-11-29). The first user is one developer or a small team on their own machines. The promise: every claim can be checked in one click, and code stays local by default. Each sprint gets its own design, and a full entry here, when it is planned.

- **Sprint 17 — Line-level citations.** Every claim in an answer cites code the model was shown. A program checks each citation, and claims without a valid one are marked unverified. Measured on a laptop tier (~8B model) and a desktop tier (~30B model).
- **Sprint 18 — Model-based neutral review.** The model's judgement on staged changes, labelled as opinion, each finding cited. It sees only the diff and its surrounding code.
- **Sprint 19 — Code graph.** A Graphify-like graph: which code calls which, imports and exports, what a change affects. It feeds answers and review.
- **Later — Voice.** Ask by voice and hear answers read aloud, locally ([ADR-0001](../adr/adr-0001-offline-first.md)).

## Format

Each sprint entry includes: Objective, Scope, Deliverables, Out of Scope, Exit Criteria.
