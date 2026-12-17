# Sprint 18 — Line-Level Citations

## Sprint Objective

RIP's promise is that a developer can check any claim in one click. Until now an answer named files and functions, and the reader had to go and find them. The model never saw a line number, and nothing checked what it said it had read.

Sprint 18 makes every sentence that names code end in a link to the few lines it came from. RIP checks that the model was really shown those lines and that the file still contains them. A sentence without such a link stays visible and is marked unverified. RIP does not check whether the lines *support* the sentence: that is measured on a labelled sample and published.

The sprint also fixes how the code panel shows its states, after a reader's comment on the Sprint 17 post: a citation is no use if the lines it opens don't stand out. The Paper theme's selection was 1.06:1 against the code.

Direction: [RIP Direction](../superpowers/specs/2026-11-28-rip-direction-design.md) (which still calls this sprint 17). Design: [Line-Level Citations](../superpowers/specs/2026-12-08-line-citations-design.md). Plan: [Line-Level Citations plan](../superpowers/plans/2026-12-08-line-citations.md). Decision record: [ADR-0024](../adr/adr-0024-line-citations.md).

## Architecture Changes

```
Before Sprint 18:
    ContextAssembly   retrieved chunks → one prompt; the model sees no line numbers
    ChatService       retrieve, assemble, generate; nothing checks the answer
    Ollama            context window left to the machine's own setting (40,960 here,
                      46% of the model on the CPU)
    Code panel        one target line; selection nearly invisible in some themes
    Held-out set      15 questions

After Sprint 18:
    app/citations/    excerpts.py  chunks → excerpts of at most 12 lines, labelled [E1]...
                      claims.py    answer → sentences → claims, and the labels in them
                      checker.py   each label valid / stale / unknown against the file now;
                                   each claim cited / unverified, with a reason
    ChatService       ... generate → check; ChatResponse.citations; the stream ends with
                      one `citations` event
    MCP               answer_question: the answer with [path:start-end], claims as data
    OllamaChatProvider  window chosen per request (8,192 for chat); RepetitionGuard
                      stops an answer that repeats a sentence a fourth time,
                      counting only while nothing new is said
    Chat page         citations are buttons that open the code panel on the range;
                      "unverified" mark; "n of m claims cite code"; the list of code the
                      model was shown when fewer than half the claims are cited
    Code panel        a range of lines highlighted; selection is the accent in all themes
    Rendered checks   Playwright opens rendered.html in Chrome in each theme and reads pixels
    Eval              40 held-out questions; claims metrics; python -m eval.citations
```

## Files Changed

84 files, 7,683 lines added and 217 removed against `main`, before this documentation (about 2,700 lines of that are backend tests).

| File | Action | Description |
|------|--------|-------------|
| `backend/app/citations/` | Created | `excerpts.py`, `claims.py`, `checker.py`, `models.py` |
| `backend/app/chat/service.py`, `schemas.py`, `models.py` | Modified | The check after the answer; `citations` on the response and on the closing stream chunk |
| `backend/app/chat/ollama_provider.py`, `repetition.py` | Modified / Created | Context window per request; the repetition guard |
| `backend/app/core/tokens.py` | Created | `count_tokens`, shared by context assembly and the window estimate |
| `backend/app/context_assembly/service.py` | Modified | Labelled excerpts, the instruction and reminder, overview of included files only |
| `backend/app/api/routes/chat.py` | Modified | The `citations` event |
| `backend/app/mcp_server/server.py`, `models.py`, `__main__.py` | Modified | `answer_question` |
| `backend/app/llm/factory.py`, `dependencies/providers.py` | Modified | `min_answer_tokens` and `stop_repeats`; the checker is wired in |
| `backend/app/system/eval_runs.py` | Modified | A fourth kind of run, `citations` |
| `backend/eval/holdout.py`, `answer_quality.py`, `answers.py`, `runs.py` | Modified | 25 new held-out questions, claims metrics, labels left out of scoring |
| `backend/eval/citations.py` | Created | `sample`, `label` and `report` for the support sample |
| `frontend/src/features/chat/` | Modified / Created | `citations.ts`, `CitationMarks.tsx`, `MarkdownMessage.tsx`, `ChatPage.tsx` |
| `frontend/src/features/code/`, `stores/uiStore.ts` | Modified | A target with an end line; the range highlight |
| `frontend/src/features/editing/DiffView.tsx` | Created | Moved out of `EditingPage.tsx` so the rendered page can use it |
| `frontend/src/assets/styles.css`, `theme/tokens.ts`, `features/code/monacoTheme.ts` | Modified | Selection is the accent; the `selection` token is gone |
| `frontend/rendered.html`, `src/rendered/states.tsx`, `rendered/states.rendered.ts`, `playwright.config.ts` | Created | The rendered checks |
| `.github/workflows/ci.yml` | Modified | A "Rendered checks" step |
| `frontend/package.json` | Modified | `@playwright/test` 1.65.2 (development only) and `test:rendered` |
| `backend/app/indexing/chroma_store.py`, `indexer.py` | Modified | A moved or copied project folder keeps every file searchable |
| `docs/adr/adr-0024-line-citations.md`, this report, chat, MCP, models, frontend, validation, API, roadmap and README | Created / Modified | Documentation |

## Vertical Slices

| Slice | Scope | Status |
|-------|-------|--------|
| 1 — Context window | Window chosen from the prompt; answer capped by the room left; `qwen3:8b` runs fully on the GPU at 8,192 | ✅ |
| 2 — Overview | The context overview lists only files whose code is in the prompt | ✅ |
| 3 — Claims | Answer → sentences → claims, label grammar | ✅ |
| 4 — Eval | 25 new held-out questions (40 in all), claims metrics, labels removed before scoring | ✅ |
| 5 — Baseline | `qwen3:8b` before any citation change, tuning and held-out, two runs each; thinking-on check | ✅ |
| 6 — Excerpts | Chunks cut into labelled excerpts of at most 12 lines, outside the code budget | ✅ |
| 7 — Checker | Labels checked against the file; claims cited or unverified with a reason; REST and stream | ✅ |
| 8 — Instruction | Eight wordings tried on the tuning set; wording 7 chosen first, then wording 8 after it cut the 14B model's claims by about 40%; both checked on held-out | ✅ |
| 8b — Repetition guard | Stops an Ollama chat answer when a sentence comes up a fourth time | ✅ |
| 9 — MCP | `answer_question` | ✅ |
| 10 — Code panel range | A target with an end line, highlighted along the range | ✅ |
| 11 — Chat page | Citation buttons, unverified marks, summary, list of shown code, copy as `(path:start-end)` | ✅ |
| 12 — Selection and rendered checks | Selection is the accent; Chrome checks in four themes | ✅ |
| 13 — Support sample | `python -m eval.citations` and Settings → Accuracy | ✅ |
| 14 — `qwen3:14b` and the sample | Baseline and final runs on the 14B model; Claude labels 100 pairs, the owner 30 | ✅ except the owner's 30 labels, which are open |
| 15 — Documentation | This report, ADR-0024, chat, MCP, models, frontend, validation, API | ✅ |
| 16 — Moved project folder | Found while trying the app: after the repository folder was moved, 258 of its files were missing from search. A full index run now takes over the old records. Confirmed on the real index: no file missing | ✅ |

## Results

Full tables with both runs of each version: [Round 4](../architecture/backend/chat.md#measuring-answer-quality). On a snapshot of v1.4.0, thinking off, window 8,192 tokens, each version run twice (first run / second run):

| `qwen3:8b`, 40 held-out questions | Before | With citations (wording 8) |
|---|---|---|
| Coverage, labels removed | 58% / 54% | **51% / 50%** |
| Coverage, counting cited files | same | 65% / 62% |
| Claims per answer (median) | 4 / 5 | 5 / 4 |
| Claims cited | – | 77% / 78% |
| Answers with under half their claims cited | – | 4 / 2 of 40 |
| Answers inventing a name | 5% / 5% | 5% / 8% |
| Refusals | 0 | 0 |
| Seconds per answer | about 7 to 8 | 8.0 / 8.2 |

| `qwen3:14b`, 40 held-out questions | Before | With citations (wording 8) |
|---|---|---|
| Coverage, labels removed | 64% / 64% | **52% / 56%** |
| Coverage, counting cited files | same | 65% / 67% |
| Claims per answer (median) | 6.5 / 7 | 6.5 / 6 |
| Claims cited | – | 73% / 73% |
| Answers with under half their claims cited | – | 3 / 4 of 40 |
| Answers inventing a name | 2 / 1 of 40 | 0 / 2 of 40 |
| Refusals | 0 | 0 |
| Seconds per answer | 64.6 / 55.1 | 57.1 / 54.6 |

**Wording 8 ships, not wording 7.** Wording 7 was chosen first, on `qwen3:8b`. Its reminder asks for "two or three full paragraphs", and with `qwen3:14b` that cut claims per answer by about 40% (held-out median 4 / 4). Wording 8 asks for the direct answer, then a full explanation that names every relevant file, class and function. With 8B the two tie; with 14B wording 8 keeps the claims.

| Cited claims that the code does not support | Claude's labels (of 50) | The owner disagreed (of 15) |
|---|---|---|
| `qwen3:8b` | 29 (58%) | open |
| `qwen3:14b` | 17 (34%) | open |

**Claude labelled the support sample.** The second column is for the owner, who labels 30 of the 100 pairs without seeing Claude's labels. Those 30 are still open. A pair counts as supported only if the sentence's main point can be seen in the cited lines; partly supported counts as not supported. Of the 46 not supported, 19 cite lines about something else, 14 are partly supported or stop before the part that matters, and 12 cite the place next to the right one, such as the file header or a signature without its body. In the sample, 29 of 50 (58%) of `qwen3:8b`'s cited claims were not supported by their lines, so "cited" means "go and look", not "true"; the owner can label their 30 with `python -m eval.citations label` in `backend`, then `python -m eval.citations report`.

## Exit Criteria

| Criterion | Result |
|-----------|--------|
| Citations are checked on every completed answer, in the app, REST, the stream and MCP | Met, covered by tests of the chat routes, the stream and the MCP tool. A check that fails leaves `citations` out, and the app says the answer was not checked |
| Both shares reported for both models: claims cited, and cited claims the code doesn't support | Met: both in the Results tables. The support share is Claude's labels until the owner's 30 are in |
| Held-out coverage and claims per answer not below the baseline beyond noise | **Coverage: missed with both models.** Strict coverage fell from 56% to 50.5% with `qwen3:8b` and from 64% to 54% with `qwen3:14b` (mean of two runs); runs of the same version differ by up to 5 points. Claims per answer: level with 8B, slightly lower with 14B (6.5 / 6 against 6.5 / 7) |
| Invented names and refusals don't rise beyond noise | Met. Invented names 5% / 5% before and 5% / 8% after with 8B, 2 / 1 and 0 / 2 of 40 with 14B; no refusals |
| Chat with `qwen3:8b` runs fully on the GPU of the reference laptop | Met: 8,192-token window, all on the GPU |
| The rendered checks pass in all four themes, locally and in CI | Locally: yes; lowest margins 3.35:1 and 3.46:1 against 3:1 needed. CI: the pull request's run is the first |
| A new ADR; chat, MCP, frontend and evaluation docs updated | Met: [ADR-0024](../adr/adr-0024-line-citations.md) and the pages listed above |

**The coverage criterion is missed, and the cost is real.** With citation labels removed, the held-out answers name fewer files in their text: 5 points fewer with 8B, 10 with 14B. The loss is files: the model writes `[E4]` instead of the path, and the reader sees the file, but the strict number does not count it. Counting cited files, the same answers score at or above the baseline with both models. Eight wordings were tried; wording 7 scored 49% / 53% with 8B and 52% / 49% with 14B, with far fewer claims on 14B. Whether to keep the wording is the owner's decision with the pull request.

## Validation Results

| Gate | Result | Notes |
|------|--------|-------|
| Ruff | ✅ | |
| MyPy | ✅ | 163 files in `app` and `eval` |
| Pytest | 1,226 passed, 2 skipped | The two Windows skips of earlier sprints. The last run, after the switch to wording 8, was in a shell that may not create symlinks: 1,220 passed, 8 skipped (the 6 symlink tests) |
| Frontend | ✅ 298 tests | typecheck, ESLint, Vitest, build |
| Rendered checks | 68 passed, locally | Four themes; the selection, the cited lines' bar, the diff signs, find highlights, caret and scrolling |
| CI | ✅ Backend and Frontend (rendered checks included) on PR #24 | The first run failed one test on Linux only: `test_paths_are_posix` built a path with backslashes, which on Linux is one file name. The test now uses the platform's separator (`0f5db28`) |

Checked by hand in the app with a real answer: a citation click opens the code panel with the cited lines highlighted, the "unverified" mark and the summary line show, all four themes are readable, nothing overflows at 800 px, and citations work with Tab and Enter.

## Known Technical Debt

- **Only sentences that name code in backticks are claims.** A sentence about behaviour that names none is never checked or marked. Reading 9 answers by hand also found a few cited sentences that were wrong.
- **About a quarter of claims are uncited** on held-out questions (23% and 22% with `qwen3:8b`, 27% in both runs with `qwen3:14b`; up to 4 of 40 answers in a run had fewer than half cited). There is no target for the share; the first measurement sets what can honestly be promised.
- **The strict coverage miss** (above), and the model repeating a sentence about 1 in 200 answers before the guard. The guard was added after the measured runs and tested by replaying 886 saved answers, not by a new run. It can let one extra copy through. The final review found that it cut off correct list answers whose items share a line, so copies are now counted only while nothing new is said; it also closes the stream before yielding the kept text, and the case that stopped a copy late is fixed.
- **Settings → Accuracy shows only the newest citations run**, which is one model. Both models' numbers are in the docs.
- **An unverified claim's reason is only in a tooltip,** so sighted keyboard and touch users do not see it.
- **The code panel no longer greys out other copies of the word under the cursor.** That grey hid the new highlights. Other copies of selected text use the accent at 30%.
- **Semantic search compares the project path as it is written,** so a project opened under a differently spelled path finds nothing until it is indexed under that path. Older than this sprint.
- **After a project folder is moved, the next full index run embeds every file once more.**
- **The support sample skips cited claims whose code can no longer be read.**
- **A list heading such as `- **`Foo`**` counts as a claim.** The design says every list item is at least one sentence.
- **Text after a code fence on the same line is read as a new line,** so a leading `# ` or `- ` there counts as a heading or list marker. Rare.
- **A file with form feeds counts lines differently from the workspace,** so a citation in it shows as stale. This fails safe.
- **A group such as `[E1-E999]` expands to 999 labels** in the data (it ends as `too_broad`, and the MCP text leaves it as written).
- **When the token budget drops every retrieved file,** the overview is empty and the model refuses. That is the honest answer; before, it was told file names without code.
- **If the token counter cannot be loaded offline,** counts are estimated at about three characters per token. A warning is logged once.
- **Ollama never goes above the model's own maximum window,** so a very large edit prompt is still cut, as before.
- **The rendered checks need Chrome,** and had not run in CI before this pull request.
- **A ~30B model does not fit** the 8 GB GPU the sprint is measured on. Only `qwen3:8b` and `qwen3:14b` were measured.

## Deferred Work

- **Cited review findings** (Sprint 19). The checker is its own module so the review can use it.
- **Checking code blocks in answers.** Only sentences are claims.
- **A model inside RIP that judges whether lines support a sentence.** Support is sampled instead.
- **Chat history** and saving chats to disk, as before.
- **The release.** v1.5.0 follows [the release process](../development/release-process.md) once the owner asks for it.

## Lessons Learned

- **A higher share can mean less was said.** Wordings 1 to 6 made answers shorter (3.4 to 4.3 claims per answer against about 5), which makes the cited share look better. Claims per answer was reported next to it for that reason, and it is what rejected those wordings. One runaway answer also held 149 of 282 claims, so the support sample takes at most three claims per answer.
- **Decide the strict number before measuring, and report both.** The design named strict coverage as the criterion. The lenient number, which counts cited files, is higher than the baseline; the strict one is lower. Reporting only one would have told a different story.
- **A prompt change can cost something elsewhere, and a small model follows what it reads last.** The chosen wording repeats the request after the code for that reason, and it still cost held-out coverage.
- **A wording tuned on one model can cap another.** "Two or three full paragraphs" suited `qwen3:8b`, which wrote about that much anyway, and cut `qwen3:14b`'s claims by 40%. Running the second model on the tuning set before choosing would have found it a day earlier.
- **Token contrast tests cannot see everything.** Monaco draws its selection before its line highlights, so the cited lines painted over a selection, and no colour test noticed. The rendered checks read the pixels Chrome drew.
- **A test that can't fail is worse than none.** One MCP test checked that the word "verified" was absent but held raw control characters in its pattern, so it never failed. Review found it.
- **Replay beats waiting.** The repetition guard was tested over 886 saved answers instead of waiting for the next loop, and stops the 4 loops and no other answer.
- **Say who labelled it.** The support share is Claude's judgement of 100 pairs. The owner's 30 blind labels say how far to trust it, and the number is published with the disagreement beside it.

---

**Sprint 18 is now FROZEN.**
