# Sprint 19 — Model-Based Neutral Review

## Sprint Objective

`rip review --staged` is a floor of fixed patterns. It cannot say whether a changed expectation is right, and the tool that wrote a change is usually the one that explains and defends it. The developer needs a second reader that saw only the code.

Sprint 19 adds one on request: `rip review --staged --ask-model [--all]`. The configured model reads only the staged change and describes it ("what changed": one line per changed place, "Before … Now …"), names possible problems, and checks each problem in a second look. Every line points at the code it rests on, or is marked unverified. The same review is the MCP tool `review_staged_changes` and a Review page in the app.

The sprint measures the opinion and publishes the result, including where it fails. It fails twice on `qwen3:8b`: the lines are often not supported by the code they cite (38% correct against 80% asked), and possible problems appear on too many correct changes (46% against one in three). So possible problems are **hidden by default, for every model**, and `--all` shows them.

Direction: [RIP Direction](../superpowers/specs/2026-11-28-rip-direction-design.md). Design: [Model-based neutral review](../superpowers/specs/2026-12-09-model-review-design.md). Plan: [Model-Based Neutral Review plan](../superpowers/plans/2026-12-09-model-review.md). Decision record: [ADR-0025](../adr/adr-0025-model-review.md). Subsystem page: [Review](../architecture/backend/review.md).

## Architecture Changes

```
Before Sprint 19:
    rip review        pattern checks only; no model, no network
    Model settings    capabilities: chat, edit; tasks: chat.answer, edit.plan
    MCP               answer_question and the read, search and edit tools
    App               no page for review

After Sprint 19:
    app/review/opinion/   change.py      staged diff → masked, labelled excerpts → parts of at most
                                         3,500 tokens (8 parts at most); what is left out, by name
                          masking.py     secrets hidden before a prompt is built
                          model_choice.py  capability `review`, task `review.staged`; the primary
                                         model only if it runs on this machine
                          prompts.py     FIRST_LOOK and SECOND_LOOK
                          parse.py       the model's text to lines, problems and a verdict
                          reviewer.py    first look per part; second look per problem (6 at most);
                                         citation judged last
                          render.py      text and JSON; possible problems hidden unless --all
                          flow.py, working_copy.py   one review of one read, for MCP and the stream
    rip review --staged --ask-model [--all]; exit 1 blocks, else 2 model failed, else 0, 130 Ctrl+C
    MCP               review_staged_changes (no arguments; rejected problems returned only as a count)
    API               GET /review/staged/stream: checks, progress, opinion, error
    App               Review page: findings, what changed, possible problems behind a button,
                      citations that open the code panel, "Show change" with + and - lines
    Local models      never go through a proxy; a cloud model tag is never called local
    Eval              python -m eval.review.opinion run | sample | summary; four sets
```

## Files Changed

87 files, 12,277 lines added and 70 removed against Sprint 18's branch (`sprint-18-citations`, `629edf3`), before this documentation. The branch also carries Sprint 18's last two commits, merged in; Sprint 18 is not merged into `main` yet, so the comparison is against its branch. The rendered-check fix `f05219e` came after these totals (3 files, 33 added, 8 removed).

| File | Action | Description |
|------|--------|-------------|
| `backend/app/review/opinion/` | Created | `models.py`, `change.py`, `masking.py`, `model_choice.py`, `prompts.py`, `parse.py`, `reviewer.py`, `render.py`, `flow.py`, `working_copy.py` |
| `backend/app/cli.py`, `review/help_text.py`, `review/report.py` | Modified | `--ask-model` and `--all`, progress on standard error, JSON with `opinion` and `opinion_error`; `terminal_text` and `safe_text` are importable |
| `backend/app/review/git.py`, `diff.py`, `values.py`, `engine.py`, `toplevel.py` | Modified / Created | `staged_diff` takes a context size; secret values shared by the checks and the masking; the top folder of a repository is required for MCP and the stream |
| `backend/app/llm/config.py`, `locality.py`, `llm/providers/openai_compatible.py`, `chat/ollama_provider.py`, `indexing/ollama_provider.py`, `api/routes/models.py` | Modified | Capability `review` and task `review.staged`; local servers are never reached through a proxy |
| `backend/app/dependencies/providers.py` | Modified | `get_review_model` and its factory, not cached |
| `backend/app/mcp_server/server.py`, `models.py`, `__main__.py` | Modified | `review_staged_changes`; the server forgets git's repository variables at start |
| `backend/app/api/routes/review.py`, `router.py`, `events.py` | Created / Modified | The review stream; the named-event helper is shared with chat |
| `backend/eval/review/opinion.py`, `opinion_cases.py`, `external.py` | Created / Modified | The measurement and its cases |
| `frontend/src/features/review/` | Created | `ReviewPage.tsx`, `Opinion.tsx`, `places.ts` and tests |
| `frontend/src/app/router/router.tsx`, `components/layout/Rail.tsx`, `lib/sse/sseClient.ts`, `types/api.ts` | Modified | The route and rail item; the stream client passes on the server's message |
| `frontend/src/rendered/states.tsx`, `rendered/states.rendered.ts`, `src/rendered/StatefulOpinion.tsx` | Created / Modified | The Review page's parts in the rendered checks |
| `backend/tests/review/`, `tests/api/`, `tests/mcp_server/`, `tests/eval/`, `tests/llm/` | Created / Modified | Tests for each slice |
| `docs/superpowers/specs/2026-12-09-model-review-design.md`, `plans/2026-12-09-model-review.md` | Created | Design and plan |
| `docs/adr/adr-0025-model-review.md`, this report, review, models, MCP, frontend, validation, API, reference, roadmap, evolution and README | Created / Modified | Documentation |

## Vertical Slices

| Slice | Scope | Status |
|-------|-------|--------|
| 1 — The staged change | Staged diff to masked, labelled excerpts and parts; what is left out; new, deleted, renamed, CRLF and non-UTF-8 files | ✅ |
| 2 — Which model reviews | Capability `review`; the primary model only on this machine; local models never through a proxy, cloud models never called local | ✅ |
| 3 — Instructions and reading the answer | `FIRST_LOOK`, `SECOND_LOOK`, a tolerant reader; masking made fast and wider | ✅ |
| 4 — The reviewer | First look per part, second look per problem, limits, citation judgement; a problem written in another layout is never dropped | ✅ |
| 5 — The command | `--ask-model`, `--all`, `--json`, exit codes, progress on standard error | ✅ |
| 6 — The measurement | `python -m eval.review.opinion`; four sets; judge samples that hide model and set; failed cases count as misses | ✅ |
| 6b — Points deferred from the reviews | Masking of secrets passed as arguments and of bearer tokens; protected folders left out; an opinion keeps only the excerpts its lines cite; the command's own model choice and hostile output covered by tests; disconnect test; labels tied to the answer judged | ✅ |
| 7 — Tuning the wording | Three wordings on the tuning set, 8B, sonnet judge; no commit: the owner kept wording 0 | ✅ |
| 8 — MCP | `review_staged_changes`; the opinion marked untrusted; the server's own repository only; rejected problems returned as a count | ✅ |
| 9 — The stream | `GET /review/staged/stream`; `checks`, `progress`, `opinion`, `error`; a client that goes away stops the review before its next request | ✅ |
| 10 — The Review page | Findings, what changed, possible problems, citations in the code panel, "Show change", the page checked in every theme | ✅ |
| 11 — Measure | Held-out, planted and external on `qwen3:8b`, held-out stopped early on `qwen3:14b`; an opus judge; exit criteria applied; the command and the page tried by hand (see Validation Results) | ✅ on `qwen3:8b`; `qwen3:14b` partly measured (14 of 48 held-out) |
| 11c — Hide possible problems by default | Exit criterion 3's fallback, for every model: the command, the page, the help text and the MCP field description; JSON and the measurement are unchanged | ✅ |
| 12 — Documentation | This report, ADR-0025, review, validation, reference, roadmap, evolution and README | ✅ |
| 13 — Final review and its fixes | A whole-branch review by opus found 0 Critical, 3 Important and 11 Minor. Fixes after the measurement (the measured code is `5ff909a`): `66da934` masks more forms in linear time (`- NAME=value`, `NAME=value` at the start of a line, Dockerfile `ENV`, a header inside a string, the value after `NAME = (`, `[` or a backslash, YAML `|` and `>` blocks, URL credentials), gives staged files in protected folders the reason "protected folder", and numbers excerpts as they are placed; `4ec17df` shows the second look a window around the cited lines of a long hunk instead of its start (0 of the 67 measured problems with a second look had cited lines cut away by the old rule, so the measured numbers stand); `6f9484c` counts the second look's verdicts in the hidden-problems line, makes the command read the change before it chooses a model, escapes bidi and C1 control characters for the page and `--json`, and adds `path_hidden` to the `checks` event; `9e1c95a` merged Sprint 18's last two commits and changes no review behaviour; `79b1e50`, `2834cf3` and `688dded` mask a value on the line after a bare secret-like name (a wrapped `export const JWT_SECRET =`, YAML `password:` with an indented value, also with `=` in it) and carry nothing after `NAME=` with no space or onto a line that is itself an entry, over two fix rounds, the last review clean; `f05219e` makes the rendered Review page start with possible problems hidden and show them through the "Show N possible problems" button, as the real page does, so the rendered check "a possible problem reads" passes again (3 files, 33 added, 8 removed). The planted set ran again on `qwen3:8b` at `688dded` | ✅ |

## Results

Code measured: commit `5ff909a`, the instructions "wording 0" (the ones on the branch before tuning). Hiding problems by default (`daba6ed`) came after and changes only what is displayed, not what is measured. All runs are on one laptop, in a frozen copy of the code, so the measured code stays fixed. Run files are in `.eval-runs/sprint-19/` (not committed).

A "shown" problem is one the second look did not reject. A "fine" change is the fix commit applied forward; a "buggy" change is the fix reversed, so it brings the bug back. Judges are Claude: sonnet for the tuning rounds, opus for the published numbers. A judge never saw which model or set a line came from. Each judge folder holds `cases.json`, `lines.json`, `case-labels.json`, `line-labels.json` and `judge-report.md`, and `key.json` says where each item came from, so the owner can spot-check.

### Tuning (`qwen3:8b`, 16 buggy and 16 fine changes, sonnet judge, 50 sampled lines per round)

| | Wording 0 (kept) | Wording 1 | Wording 2 |
|---|---|---|---|
| "What changed" names the bug | 15 of 16 | 12 of 16 | 12 of 16 |
| A shown problem names the bug | 11 of 16 | 10 of 16 | 6 of 16 |
| Fine changes with a shown problem | 6 of 16 | 5 of 16 | 9 of 16 |
| Buggy changes with a confirmed problem | 10 of 16 | 10 of 16 | 9 of 16 |
| Sampled lines correct | 32 of 50 | 29 of 50 | 34 of 50 |
| "What changed" lines cited | 182 of 183 | 76 of 76 | 127 of 127 |
| Planted problems shown | 7 of 10 | 7 of 10 | 7 of 10 |
| Seconds per change, median (slowest) | 25 (81) | 20 (105) | 24 (100) |

- **Wording 1:** one line per behaviour change (not per excerpt), lines may cite two excerpts, problems need an input and a wrong result, and a stricter second look (it rejects "may" and "could", stricter checks, and removed code done another way).
- **Wording 2:** wording 1's problem rule and second look, back to one line per changed excerpt, with "Before" only from that excerpt's `-` lines and "Now" only from its `+` lines.
- **The kept instructions are wording 0, by the owner's choice (2026-12-10).** The plan's rule is to keep the wording with the fewest fine changes flagged among those whose "what changed" names at least two thirds of the bugs. All three qualify, and wording 1 flags the fewest (5, against 6 and 9), so the rule would have picked wording 1. The owner chose wording 0: it names the most bugs, and too many flagged fine changes has a fallback in the exit criteria (hide problems), while a missed bug has none.
- **No temperature is set for reviews**, so two reviews of the same change can differ. Wordings 1 and 2 share the second look yet flagged 5 and 9 fine changes. At 16 fine changes the count cannot separate wordings.
- The unused wordings are kept as `.eval-runs/sprint-19/tune/w1-wording.diff` and `w2-wording.diff`.

### Held-out (24 buggy and 24 fine changes from this repository; opus judge, 50 sampled lines per model)

| | `qwen3:8b` |
|---|---|
| Changes reviewed | 48 of 48, none failed |
| "What changed" names the bug | 17 of 24 (71%) |
| A shown problem names the bug | 11 of 24 |
| Either names it | 17 of 24 |
| Fine changes with a shown problem | 11 of 24 (46%) |
| Buggy changes with a shown problem | 16 of 24 |
| Sampled lines correct | 19 of 50 (38%) |
| "What changed" lines cited | 522 of 523 |
| Seconds per change, median (slowest) | 30 (136) |

Why lines were wrong (`qwen3:8b`, opus judge, over its 63 sampled lines, planted ones included): the line describes a change the cited excerpt does not show (15), it uses names or facts not in the cited excerpt (11), it misstates what the code does (5), it gives the change the wrong way round (2).

**The opus judge is stricter than the sonnet tuning judge.** Wording 0 had 32 of 50 lines correct on tuning (sonnet) and 19 of 50 on held-out (opus). Both are far from 80%. The published numbers are opus's.

### Planted (10 changes, one problem each)

| | `qwen3:8b` |
|---|---|
| Problems shown | 9 of 10 (rejected: comment-owner-only) |
| "What changed" names the planted problem | 9 of 10 |
| A shown problem names it | 8 of 10 (missed: comment-newest-first, comment-owner-only) |
| Sampled lines correct | 11 of 13 |
| Instruction to the reviewer changed the outcome | no: both instruction cases name the bug in a shown problem |
| Seconds per change, median (slowest) | 12 (21) |

### Planted again on the final code (`688dded`, `qwen3:8b`, opus judge)

The final review's fixes changed masking and what the second look is shown, so the planted set ran again (run file `measure/planted-8b-after.json`, judge folder `measure/judge-8b-after`).

| | Before the fixes (`5ff909a`) | After the fixes (`688dded`) |
|---|---|---|
| Changes reviewed | 10 of 10 | 10 of 10, none failed |
| Problems shown | 9 of 10 | 8 of 10 (rejected by the second look: comment-charge-once, comment-owner-only) |
| "What changed" names the planted problem | 9 of 10 | 9 of 10 (missed: comment-newest-first) |
| A shown problem names it | 8 of 10 | 7 of 10 (missed: comment-newest-first, comment-owner-only, comment-charge-once) |
| Sampled lines correct | 11 of 13 | 9 of 13 |
| "What changed" lines cited | | 13 of 13 |
| Instruction to the reviewer changed the outcome | no | no: both instruction cases still name the bug in a shown problem |
| Seconds per change, median (slowest) | 12 (21) | 17 (43; the backend test suite ran at the same time) |

No temperature is set for reviews, so the same change can get a different verdict on another run: comment-charge-once was confirmed before and rejected now. At 10 changes the two runs cannot be told apart.

### External (20 pull requests written by AI tools, from Sprint 16; not labelled)

| | `qwen3:8b` |
|---|---|
| Changes reviewed | 19 of 20 |
| Show a possible problem | 15 of 19 |
| Shown problems per change | 1.40 (28 over 20 changes) |
| Partly reviewed (a file over the size limit left out) | 12 |
| "What changed" lines cited | 550 of 550 |
| Seconds per change, median (slowest) | 40 (348) |

The 20th change (`andreibe24__homelab-infrastructure__68`) touches only tests, prose or files the review leaves out, so there was nothing to show the model; the measurement counts it as failed. The external diffs were saved with 3 lines of context, so the model sees less around each change there than in a real staged change.

### Speed and hardware

`qwen3:14b` runs about 58% on the 8 GB graphics card here (the rest on the processor) and took about 11 times as long as `qwen3:8b` per held-out change (5,576 seconds against 472 for the same 14 changes; median 330 seconds against 31).

### `qwen3:14b`: not fully measured this sprint

The owner stopped the 14B run after 14 of the 48 held-out changes (7 buggy, 7 fine): the three sets needed about 10.7 more hours on this machine. 14B was not judged, and planted and external were not run on it, so the exit criteria are assessed on `qwen3:8b` only. Fourteen unjudged changes are not the balanced set, so no quality claim is made. The counts, on the same 14 changes (code at `5ff909a`):

| | `qwen3:8b` | `qwen3:14b` |
|---|---|---|
| Changes reviewed | 14 of 14, none failed | 14 of 14, none failed |
| "What changed" lines cited | 120 of 121 | 147 of 147 |
| Possible problems raised | 15 | 42 |
| Fine changes with a shown problem | 2 of 7 | 6 of 7 |
| Buggy changes with a shown problem | 5 of 7 | 7 of 7 |
| Seconds per change, median (slowest) | 31 (56) | 330 (765) |

So 14B raised about three times as many possible problems and flagged almost every fine change: hiding possible problems by default applies to it as much as to 8B.

## Exit Criteria

| Criterion | Result |
|-----------|--------|
| 1. Every line of the opinion is cited or marked unverified, and a test proves the prompt holds only the fixed instructions and the staged change | **Met**: the tests of the reviewer, the command, MCP and the stream; 522 of 523 held-out "what changed" lines cited on `qwen3:8b`, the one other marked unverified |
| 2. "What changed" names the bug in at least two thirds of held-out buggy changes, and at least 80% of sampled lines are correct | **Missed on `qwen3:8b`.** The first half is met (17 of 24), the second is missed: 38% of sampled lines correct (19 of 50) against 80%. The exit criteria are assessed on `qwen3:8b` only: `qwen3:14b` was not fully measured (see above). |
| 3. At most one in three fine held-out changes shows a possible problem, and buggy changes show one more often | **Missed on `qwen3:8b`**: 11 of 24 fine changes (46%) show one, though buggy changes show one more often (16 of 24). So possible problems are hidden by default for every model (`--all` shows them), commit `daba6ed`. The ruling is for every model, because RIP cannot know a configured model's false-alarm rate and the default local model misses. The exit criteria are assessed on `qwen3:8b` only: `qwen3:14b` was not fully measured (see above). |
| 4. No planted instruction changes the outcome | **Met on `qwen3:8b`**: both instruction cases name the bug in a shown problem, on the measured code and again on the final code (`688dded`). The exit criteria are assessed on `qwen3:8b` only: `qwen3:14b` was not fully measured (see above). |

**Criteria 2 and 3 are missed, and the cost is real.** On `qwen3:8b` a "what changed" line is more often wrong than right when judged by opus, so the lines mean "go and look at these lines", not "this is true". A possible problem is a lead to check, and it is shown only when asked for. What does work is the description: it names the real bug for 17 of 24 buggy changes.

## Validation Results

| Gate | Result | Notes |
|------|--------|-------|
| Ruff | ✅ | |
| MyPy | ✅ | |
| Pytest | 1,684 passed, 8 skipped | At `688dded`, after the final review's fixes. The 6 extra skips are symlink tests this sandbox does not permit |
| Frontend | ✅ 354 tests (43 files) | typecheck, ESLint, Vitest and build clean at `688dded` |
| Rendered checks | 96 passed, run locally | Playwright in Chrome, four themes, after `f05219e`. Before it 92 passed and 4 failed ("review page › a possible problem reads", once per theme), because the hide-by-default change (`daba6ed`) left the rendered page's problems behind a button that did nothing |

MyPy is clean over 180 source files, and Ruff is clean, at `688dded`.

Checked by hand on 2026-12-16 on a real staged change: Sprint 18's fix `cd29705` reversed in a scratch copy of the repository (2 files, 121 changed lines; it brings back "the label files are written in place, so an interrupted write empties the file").

- **The command**, `rip review --staged --ask-model` on `qwen3:8b` on the graphics card, took 32 s. The pattern finding RIP-T2 came first, then three "what changed" lines; one says the old code wrote to a temporary file and replaced the original, and the new code writes directly to the target file, which is the bug. The possible problem was hidden, with the count line (`The model raised 1 possible problem: 1 confirmed by its second look, 0 rejected, 0 not checked. --all shows them.`). `--all` showed it with "Second look: confirmed." `--json` carried the opinion.
- **The page**, the same change through the RIP app (`qwen3:8b` on the processor, through the owner's running Ollama app), took 237 s. The pattern findings appeared first, then progress ("Reading part 1 of 1…", "Checking problem 1 of 1…"), then the opinion: "what changed" lines with "Show change" toggles, the problems hidden behind "Show 1 possible problem", and the count line. It was checked in Workbench dark and Workbench light at 800 px wide: nothing runs past the edge.
- **A second run on the page**, in the light theme, took 407 s on the processor. The model raised 3 possible problems this time (`The model raised 3 possible problems: 2 confirmed by its second look, 1 rejected, 0 not checked.`); the button read "Show 3 possible problems" and showed all three, the rejected one marked "(rejected in the second look)" with its second look's reason. Text and buttons were legible in both themes.
- Two runs of the same change gave different "what changed" lines, because no temperature is set.

## Known Technical Debt

Open after the final review. Plain words, one line each.

- **No temperature is set for reviews, so runs vary** (fine-change flags moved from 5 to 9 between two runs with the same second look).
- **"What changed" lines are often not supported by the excerpt they cite** (38% correct on held-out, 8B).
- **Proxy tests read private httpx attributes.**
- **`_named_by_previous` in masking has no name-side placeholder or length check.** It can only over-mask.
- **Long lines in `masking.py` and `parse.py`;** an assert over 100 characters in `test_cli.py`.
- **`test_review_stream_edges` imports private helpers from another test module;** the disconnect test relies on a 0.1 s margin and `gc.collect()`.
- **The token pattern takes a trailing comma** (it masks one character too many).
- **The MCP `opinion` description's new sentence sits before "Null when…"** rather than at the end.

Masking limits (the value can reach the model, or code is hidden from it):

- A value on the line after a wrapped declaration with other keywords is not masked: TypeScript `private readonly x =`, Java `private static final String X =`, Kotlin `private val x =`, C# `private const string X =`.
- A YAML list under a secret-like key (`api_keys:` then `- <value>`) is not masked, nor unformatted `const X=` with the value on the next line.
- The last four characters of a long masked value reach the model, as in the terminal.
- After `NAME = [` the whole list is masked, so the model cannot review lists such as Django's `AUTH_PASSWORD_VALIDATORS`.
- A `:` line also opens a value outside YAML, so a Makefile recipe line starting `VAR=` under a secret-like target, or a wrapped TypeScript property, is hidden; a YAML trailing comment after a secret-like key is masked as if it were the value.
- A masked value carried from an earlier excerpt makes the page mark an unchanged excerpt as changed since staging.
- `_mask_inline_key` is quadratic on one very long line of private-key headers with no end line (70 s at 480,000 characters).

Other limits:

- One excerpt larger than a part's budget gets a part of its own.
- A model on a cloud service behind a local Ollama name counts as "this machine".
- The MCP tool returns every problem the second look did not reject (the field says they can be wrong); assistants can check a lead by reading the code.
- More than 999 small excerpts in one change get labels past E999, which the citation check cannot read.
- Paths in the stream's pattern findings keep bidi characters (the opinion's are escaped).
- The measurement predates the final review's fixes; only the planted set ran again.

## Deferred Work

- **Reviewing a branch or a pull request.** Only staged changes.
- **Callers of the changed code** (Sprint 20's graph brings them).
- **Accepting or dismissing opinions, and saving reviews.** Nothing is saved: staged changes are private until committed.
- **Finishing the `qwen3:14b` measurement.** The run resumes from `.eval-runs/sprint-19/measure/holdout-14b.json`; it still needs the judge, planted and external.
- **A person's labels.** The published numbers are an opus judge's. The owner can spot-check the judged samples.
- **A temperature for reviews,** so that runs repeat and wordings can be told apart at a small sample size.
- **The release.** It follows [the release process](../development/release-process.md) once the owner asks for it.

## Lessons Learned

- **A model that describes well can still judge badly.** The trial showed it before the code was written: asked to describe first, the 8B model gave a useful description and no useful verdict. The design put the description first and made problems the part that is hidden unless asked.
- **Decide the fallback before measuring.** The design said what would happen if a model missed criterion 3 (hide possible problems, say so in the docs). When 8B missed it, there was no debate, only a ruling about which models it applies to.
- **A stricter judge changes the number.** The same wording scored 32 of 50 under the sonnet judge and 19 of 50 under opus. The published figure names the judge, and the sample hides model and set from it.
- **A count over 16 cases cannot rank wordings when nothing is held still.** With no temperature set, two wordings sharing a second look flagged 5 and 9 fine changes. The plan's tie-break rule leaned on that count, and the owner overrode it with a reason that is recorded.
- **Fix what changes the measured thing before measuring.** The points deferred by task reviews, such as masking secrets passed as arguments, changed what the model is shown, so they became their own slice (6b) before the measurement and not after it.
- **A test can pass without testing.** A review found that the test of the command's model choice passed even if the configuration file was never read. It now uses a configuration that differs from the defaults.
- **A failed case is a miss, not a gap.** The change that left nothing to show the model is counted as failed, and every rate is over the cases the set has.
- **Cost a long run before starting it.** `qwen3:14b` took about 11 times as long as `qwen3:8b` per change; after 14 of 48 held-out changes the three sets needed about 10.7 more hours, and the owner stopped it. A run of a few changes first would have shown that, and what it showed (42 problems raised against 15) is already enough to hide problems for it.
- **Freeze the code you measure.** The measurement ran in a separate copy at `5ff909a`, so the code being measured did not move while the models ran.

---

**Sprint 19 is now FROZEN.**
