# RIP Direction: Trustworthy Answers and Neutral Review

> **Status:** Approved (2026-11-29), revised after an adversarial review
> **Date:** 2026-11-28
> **Scope:** Product direction for the sprints after v1.2.0. Each sprint below gets its own design before it is built.

## Intent

RIP should be the tool a developer reaches for when they need answers about their own code that they can **check in one click**, without the code ever having to leave their machine.

Two forces make this worth building now:

- **Data retention.** A small company cannot negotiate a no-retention deal with a hosted model provider. Every developer should have the option of a capable assistant that runs on their own hardware: open, extensible, theirs. The owner's analogy is Linux.
- **AI-written code outpaces review.** Developers now produce thousands of lines a day with AI coding tools, and review has not kept up. Worse, the tool that wrote the code is also the one that defends it. The owner's example: an AI copied a real secret from `.env` into an `.env.example` comment, then wrote a test asserting that exact value.

RIP accepts being **slower** than hosted AI on answers. In exchange it has to be **reliable and traceable**. That trade is the product.

## Who it is for, first

**One developer or a small team, on their own machines.** This is what RIP already is: a local app with a local model (Ollama), one project at a time, plus an MCP server for AI agents. The first user of review is the developer, before they commit, not an AI agent.

Later, not designed here:

- **Organizations on a shared server**, where managers and decision makers ask what a change would affect. This needs several users, sign-in, and permissions on who sees which code. It gets its own design once the single-developer product has proven the reliability promise.
- **Accepting large edits or merges.** Out of scope until there is evidence that local models do it reliably.

## The promise: check in one click

Every claim in an answer, and every review finding, links to the exact file and line it rests on, so the developer can confirm it in one click.

- **What a program checks on every answer:** each citation points at code the model was actually shown, at a real line in the file's current content, within a narrow range.
- **What no program checks:** whether the line *supports* the claim. RIP does not claim to check that. Instead it **measures** how often a valid citation does not support its claim, on a labelled sample, and reports that number with every release.
- **What the developer sees:** a claim without a valid citation is shown and **marked unverified**, never hidden.

The owner chose this over "trust without checking", which would have needed a second model to judge every claim: slower, and that judge can be wrong too.

## Principles (the yardstick for every sprint)

1. **Every claim is traceable** (above).
2. **Local by default, visibly.**
   - With only Ollama configured, nothing leaves the machine (ADR-0001).
   - Hosted providers stay opt-in per task (ADR-0018), and the app shows a permanent indicator whenever a task is set to send code to a hosted model.
   - Review never sends code to a hosted model unless the developer configured review itself to use one.
3. **Secret files are never read.** RIP keeps its rule that `.env`, credentials and keys are never read or indexed. Secret checks work from patterns (key and token formats, high-entropy strings, secret-like names), not from knowing real values. That is the owner's decision.
4. **Measured, or it did not happen.**
   - A change ships only if it beats run-to-run noise on the held-out set, and invented names and refusals don't rise (the Sprint 14 rule).
   - The held-out set grows enough that one question no longer moves the result by about 7 points.
5. **Accessible and good: two reference machines.** Every promise is measured on both:
   - a **laptop tier** (an ~8B model);
   - a **desktop tier** (an ~30B model).
   
   The traceability promise is enforced by code, so it holds on both: a weaker model gets more claims marked unverified, never hidden ones. Quality numbers are published for each tier, so a developer knows what their machine gets.
6. **Curated, not improvised.** Each sprint ships its prompt template and its MCP tool, tuned and measured.
7. **The existing rules stay.** No model writes files directly. No silent provider or model switch after an error. No dependency without discussion.

## Goals

- Secret and test-integrity problems in staged changes are caught before commit, fast enough to run on every commit.
- Every claim in an answer can be checked in one click, and the share of claims with a valid citation is measured on both tiers.
- A neutral, model-based review of staged changes that developers act on rather than ignore.
- Later, a code graph that shows what a change affects and improves both answers and review.

## Non-goals

- Multiple users, accounts, a central server, team permissions.
- Competing with hosted AI on answer speed. The commit hook is the exception: it must be fast, which is why it runs no model.
- Autonomous edits or merges.
- Voice before the reliability work is done.

## Anti-goals (failure even if it "works")

- Citations that pass the check without being precise:
  - citing a whole chunk;
  - making fewer claims to raise the share;
  - pointing at lines whose content changed after indexing.
- A review that raises so many false alarms that developers stop reading it, or a hook so slow that they skip it with `--no-verify`.
- A "neutral" reviewer that sees the authoring conversation, the author's explanation, or who wrote the code.
- Code leaving the machine without the developer seeing that it will.
- A reliability claim nobody can check: a number not produced by the evaluation tooling.

## Where things stand (evidence)

- **Index freshness is solved:** v1.2.0 updates changed files before answering.
- **Answer coverage plateaus:** on a current index, held-out coverage is about 62–67%, with 0% refusals and no invented names. Two rounds of prompt wording did not raise it (Sprint 14). The held-out set has 15 questions, and two runs of one version differ by about 5 points.
- **Line numbers exist but the model never sees them.** Chunks store `start_line` and `end_line`, but the model gets `File: <path>` and the code with no line numbers (`backend/app/context_assembly/service.py:186`).
- **The context overview names files whose code the budget may have cut** (`service.py:153` vs `:160-185`), so a model can cite code it never saw.
- **`ChatService` doesn't report which chunks were included.** The stream carries only content (`backend/app/chat/models.py:46-51`), and MCP has no answer tool (`backend/app/mcp_server/server.py`).
- **The Ollama context window is never set**, only the output cap (`backend/app/chat/ollama_provider.py:112-114`). The context budget is a fixed 4,000 tokens (`service.py:79`).
- **There is no command-line tool and no git integration.** The Python package is still named `local-openclaw` (`pyproject.toml:2`).
- **Answers take about 26–114 s on the current machine.**

## Approaches considered (order of work)

| | Order | Trade-off | Decision |
|---|---|---|---|
| A | Diagnose answer misses → code graph → voice (the roadmap before this session) | Builds the graph before answers can be trusted; voice serves no stated audience | Rejected |
| B | Citations → code graph → review → voice | The owner's sharper pain, trusting AI-written code, waits two sprints | Rejected |
| C | Citations → neutral review → code graph → voice | The first draft of this document. The review's model-free checks wait behind citations they don't need | Superseded |
| D | **Secret checks → citations → model review → code graph → voice** | The fastest relief for the sharpest pain ships first, with no model and no citations needed. Model-based review waits until citations exist | **Chosen by the owner** |

## The sprints

### Sprint 16: secret and test-integrity checks before commit

**Outcome:** a developer runs `rip review --staged`, or lets an optional git hook run it, and within seconds sees deterministic findings on their staged changes, each with file and line.

- **First Checks**, all from patterns, no secret files read:
  - a secret-like file staged (`.env`, keys, credentials);
  - a secret-looking string (key and token formats, high-entropy strings next to secret-like names) added anywhere, including comments and example files;
  - a test asserting a secret-looking literal.
  
  The exact rule set is left to this sprint's design.
- **Accepted limit:** a real value that doesn't look like a secret, copied from `.env`, is not caught. Catching it would mean reading `.env`, which the owner ruled out.
- **Reads staged content** (the git index), not the working tree.
- **Delivery:**
  - a command-line entry point, and installation that makes it available;
  - the package rename away from `local-openclaw` belongs here;
  - an optional hook installed only on request, which blocks a commit only if the developer configured it to;
  - findings visible in the app too.
- **Measured on a set of diffs:** recall on planted problems and false alarms on clean diffs. The planted problems come from real incidents and public examples, not only from cases written by the person writing the rules. Time per commit is measured too.
- **Before building, compare with existing scanners** (gitleaks, detect-secrets) so RIP adds value on top of them instead of duplicating them. The owner did not choose to depend on one.

**Exit criteria:**
- each Check has a planted-problem test and a clean counterpart;
- recall, false alarms and time per commit are reported;
- nothing leaves the machine.

### Sprint 17: line-level citations

**Outcome:** every claim in an answer cites code the model was shown, the citation is checked by a program, and the app opens the cited lines in one click.

- **Cheap for small models:** each excerpt in the context gets a short ID, the model cites IDs (and lines inside an excerpt if needed), and RIP maps them to `path:line`. This replaces writing a number on every line, which would cost about 20–35% of the context budget.
- **What the checker confirms:** the cited excerpt was in this answer's context; the cited range is within a width limit; the file's content still matches what was indexed. Otherwise the citation is shown as stale.
- **The context overview lists only files whose code is included.** The Ollama context window is set explicitly, so nothing is cut silently.
- **Plumbing:**
  - `ChatService` reports which chunks were included;
  - citations and their check results come back as structured data in REST, the stream and a new MCP answer tool.
- **Measured, on both tiers:**
  - the share of claims with a valid citation;
  - the share of valid citations that don't support their claim, on a labelled sample;
  - coverage, invented names and refusals, on a larger held-out set.
- **Too many unverified claims:** what the app shows when most claims are unverified (for example, falling back to a "sources used" panel) is decided in this sprint's design, from the first measurement.

**Exit criteria:**
- citations are checked on every answer;
- both shares are reported on both tiers;
- held-out coverage is not lower than v1.2.0's, beyond noise.

### Sprint 18: model-based neutral review

**Outcome:** `rip review` adds the model's judgement on staged changes, labelled as opinion, each finding cited under the Sprint 17 rule. It runs on demand, not in the hook, because it takes too long.

- **Neutral by construction:**
  - the reviewer gets only the diff and its surrounding code, never the authoring conversation, explanation or identity;
  - it treats comments and tests in the diff as claims to check, not as evidence;
  - the review shows which model reviewed.
- **Measured on the Sprint 16 diff set plus design-level problems:** recall, false alarms per diff, and the share of findings with a valid citation, on both tiers.

### Sprint 19: code graph

**Outcome:** RIP knows which code calls which, what each file imports and exports, and what a change affects. This is the Graphify-like capability.

- Answers use it to pull in related code that semantic search misses, measured against the Sprint 17 baseline.
- Review uses it to show what a diff affects.
- Whether to build the graph or reuse an existing graph tool over MCP is decided in this sprint's design.

### Later: voice

Ask by voice and hear answers read aloud. Speech has to run locally (ADR-0001). The owner wants it, so it stays on the roadmap, after the sprints above.

## Constraints

- Frozen decisions stay: ADR-0001 (offline-first), ADR-0004 and ADR-0012 (retrieval and ChatService never index), ADR-0013 (orchestration at entry points), ADR-0018 (hosted providers opt-in per task).
- Secret-like files stay unreadable (principle 3).
- No new dependencies without discussion.
- Every sprint must work on, and be measured on, the laptop tier as well as the desktop tier.

## Left to each sprint's design

- Sprint 16: the exact Check rules, how the command is installed and named, the hook's install and opt-out, and where RIP stands relative to existing scanners.
- Sprint 17: the citation format, how answers are split into claims, the width limit, the fallback when most claims are unverified, the size of the held-out set, and the exact models for each tier.
- Sprint 18: the reviewer's prompt and finding format.
- Sprint 19: build or reuse, and how the graph is stored.

Each follows the usual path: design, then plan, then implementation with reviews.

## Decisions taken while drafting

| Decision | By | Why |
|---|---|---|
| First user: one developer or a small team | Owner | It is what RIP already is, and it proves reliability before scale |
| Uncited claims are shown, marked unverified | Owner | Keeps useful answers honest |
| Promise: check in one click, not trust without checking | Owner | No judge model; the gap is measured instead |
| Review runs before commit, on demand or from a hook | Owner | Catches AI-written problems while they are cheapest to fix |
| Secret checks use patterns, never read secret files | Owner | Keeps an existing safety rule |
| Model-free checks ship first | Owner | Fastest relief for the sharpest pain |
| Two reference tiers, laptop and desktop | Proposed in this document, from the owner's "accessible and good at the same time" | The traceability promise is enforced in code, so it holds on both; quality is published for each |
| The hook runs only the model-free checks | Proposed in this document | Answers take 26–114 s; a slow hook gets skipped |
| A permanent indicator for hosted providers | Proposed in this document | Makes "local by default" visible |
| Excerpt IDs instead of numbering every line | Proposed in this document | Saves 20–35% of the context budget and is easier for small models |

## Open questions (none block Sprint 16)

- **Should review also run on pull requests** once the commit-time version proves itself?
- **What citation-share numbers are good enough to state publicly?** To be set from Sprint 17's first measurement.
