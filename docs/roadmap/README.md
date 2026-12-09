# Roadmap

> **Status:** Living document — updated each sprint.

## Purpose

Documents what has shipped and the forward plan.

## Releases

- **v1.4.0** (2026-12-05) — Sprint 17. A new UI: an icon rail, a top bar with a project switcher over the ten most recent projects, and a read-only code panel beside any screen that opens a file at a line, with "Open in editor" for VS Code. Four themes (Workbench dark and light, Paper, Instrument) plus System, with every text pair the screens use at WCAG AA. The Repository page is folded into the Dashboard (`/repository` redirects), and Settings shows the commands that connect an MCP client and the latest measured accuracy. Repository scans are cached until the tree changes (`refresh=true` rescans), eval commands save each run to `.eval-runs/`, and `GET /api/v1/system/eval-runs` and `GET /api/v1/system/mcp-connection` are new ([freeze report](../sprints/sprint-17.md), [Frontend overview](../architecture/frontend/overview.md)).
- **v1.3.0** (2026-11-30) — Sprint 16. `rip review --staged` checks staged changes before a commit for problems AI coding tools introduce: secrets carried into tests and example files, tests skipped or stripped of assertions, and silenced or swallowed errors. It uses patterns only, with no model and no network, and never reads secret files; a staged secret file always blocks. An optional pre-commit hook runs the same checks and lets commits through if RIP itself can't run. RIP now installs as a `rip` command (`uv tool install --from . repository-intelligence-platform`); the MCP launch command is unchanged ([ADR-0023](../adr/adr-0023-ai-code-checks.md), [Review](../architecture/backend/review.md)).
- **v1.2.0** (2026-11-28) — Sprint 15. Answers and semantic search reflect the files as they are now: chat, semantic search, edit planning and MCP `search_semantic` first update the files changed since indexing, for at most `RIP_INDEXING_REFRESH_SECONDS` (default 15; `0` turns it off), finish the rest in the background and say when files could not be included. The Dashboard's Indexing tile shows the real index state. API responses gain an `index` field, the chat stream sends `index-progress`, `index` and `error` events, and `GET /api/v1/workspace/index-status` is new ([ADR-0022](../adr/adr-0022-index-freshness.md)).
- **v1.1.0** (2026-11-27) — Sprint 14. Chat answers explain how the code works (held-out answer coverage 31% → 43%, no more invented names), measured with `python -m eval.answers`; a looping model can no longer write one answer for hours. RIP's data moves from `.local_openclaw` to `.rip` automatically on first start, and settings use `RIP_` (`LOC_` still works, with a warning). If a repository's `.gitignore` lists `.local_openclaw/`, add `.rip/` ([ADR-0021](../adr/adr-0021-rip-storage-and-settings-names.md)).
- **v1.0.0** (2026-11-26) — first stable release. On top of Sprints 12.1 to 13: an API token with a one-use sign-in link, the MCP server for AI agents, search ranking measured and improved on a held-out set, screenshots, and CI on every pull request. Release steps: [release process](../development/release-process.md).

## Completed Milestones

- Sprint 12.1 — Project Initialization Service
- Sprint 12.2 — Repository-Aware Answer Quality
- Sprint 13 — CWD-Independent Project Persistence (persistence identity derives from the opened project root, never the process working directory; project-scoped retrieval; Windows file-handle cleanup; runtime-verified)
- Sprint 14 — Response Quality: answers measured and made to explain the code flow; runaway answers capped; `.local_openclaw`/`LOC_` renamed to `.rip`/`RIP_` ([freeze report](../sprints/sprint-14.md); results in [Measuring Answer Quality](../architecture/backend/chat.md#measuring-answer-quality)). Deeper explanations without a cost elsewhere are deferred: two rounds of prompt wording did not produce them.
- Sprint 15 — Index freshness: answers and semantic search update changed files first, up to a time limit ([freeze report](../sprints/sprint-15.md), [ADR-0022](../adr/adr-0022-index-freshness.md)). On a deliberately stale index, held-out coverage 53.9% / 56.7% without it, 65.6% / 65.0% with it; a check with nothing changed takes 0.12 s warm.
- Sprint 16 — AI code checks before commit: `rip review --staged` and an optional pre-commit hook ([freeze report](../sprints/sprint-16.md), [ADR-0023](../adr/adr-0023-ai-code-checks.md)). 50 of 50 planted problems caught; 0.049 false alarms per commit on this repository's 122 commits; 0 false alarms on 119 external AI-written pull requests; about 0.0015 s per commit.
- Sprint 17 — UI redesign: a new shell (icon rail, top bar with a project switcher, and a read-only code panel with "Open in editor"), four themes plus System with every text pair at WCAG AA, a shared component kit, and a guard test against hard-coded colours ([freeze report](../sprints/sprint-17.md)). The Dashboard absorbs the repository statistics, Settings gains MCP commands and Accuracy, and eval runs are saved to `.eval-runs/`. Hard-coded colours in components went from 207 to 0.
- Sprint 18 — Line-level citations: an answer's sentences that name code end in a link to the few lines they came from, RIP checks that the model was shown those lines and that the file still has them, and a sentence without such a link is marked unverified ([freeze report](../sprints/sprint-18.md), [ADR-0024](../adr/adr-0024-line-citations.md)). The model is shown code in labelled excerpts of at most 12 lines; a click on a citation opens the code panel with the range highlighted. REST gets `citations` on `POST /chat` and a `citations` stream event, and MCP gets `answer_question`. Ollama's context window is now chosen per request, so chat on `qwen3:8b` runs fully on the GPU. On the 40 held-out questions, 77% and 78% of claims were cited over two runs with `qwen3:8b`, and 73% in both with `qwen3:14b`; up to 4 of 40 answers in a run had fewer than half cited. **One exit criterion was missed:** held-out coverage with citation labels removed fell from 56% to 50.5% with `qwen3:8b` and from 64% to 54% with `qwen3:14b` (two runs of the same version differ by up to 5 points); nearly all of it is files now cited by label instead of named in the text, and counting cited files coverage is at or above the baseline. The owner decides with the pull request. "Cited" means the lines exist, not that the sentence is true: the share of cited claims the code does not support was sampled, and Claude labelled the sample ([Round 4](../architecture/backend/chat.md#measuring-answer-quality)). The selection is now the accent in every theme (it was 1.06:1 against the code in Paper), and a rendered check in Chrome keeps the code panel's states apart in all four themes. The held-out set grew from 15 to 40 questions, so earlier retrieval and coverage numbers compare only with the original 15.

## Planned Milestones

The direction and its reasons: [RIP Direction](../superpowers/specs/2026-11-28-rip-direction-design.md) (approved 2026-11-29). The first user is one developer or a small team on their own machines. The promise: every claim can be checked in one click, and code stays local by default. Each sprint gets its own design, and a full entry here, when it is planned.

- **Sprint 19 — Model-based neutral review.** The model's judgement on staged changes, labelled as opinion, each finding cited. It sees only the diff and its surrounding code.
- **Sprint 20 — Code graph.** A Graphify-like graph: which code calls which, imports and exports, what a change affects. It feeds answers and review.
- **Sprint 21 — Report mode.** Root-cause analysis comes first, then three reports: a repository report, a change report and a question report.
- **Pause.** Development pauses after Sprint 21.
- **Later — Saving to disk.**
- **Later, after saving to disk — Voice.** Ask by voice and hear answers read aloud, locally ([ADR-0001](../adr/adr-0001-offline-first.md)).

## Format

Each sprint entry includes: Objective, Scope, Deliverables, Out of Scope, Exit Criteria.
