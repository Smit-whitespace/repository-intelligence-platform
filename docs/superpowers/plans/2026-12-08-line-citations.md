# Sprint 18 — Line-Level Citations Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Every sentence in an answer that names code links to the few lines it came from, RIP checks that link, and both citation numbers are measured on two models.

**Architecture:** Context assembly splits the chosen code into excerpts of at most 12 lines labelled `[E1]`, `[E2]`, …. A new `app/citations` module splits the finished answer into sentences, reads the labels and checks each against the files on disk. `ChatService` runs it after every answer; REST, the stream, a new MCP tool and the chat page show the result. `OllamaChatProvider` picks a context window that fits each prompt.

**Tech Stack:** FastAPI, Pydantic, tiktoken, the `ollama` client, MCP SDK, pytest; React 19, TypeScript 5.9, Tailwind 3, zustand, monaco-editor 0.55, Vitest; Playwright (new, development only).

**Spec:** `docs/superpowers/specs/2026-12-08-line-citations-design.md` (approved 2026-12-08). Read it before starting; this plan argues from it.

## Global Constraints

- ADR-0004 and ADR-0012 stand: retrieval and `ChatService` never index.
- Files are read only through `RepositoryWorkspace`. Secret-like files are never read, including `~/.rip/api.token`.
- No silent provider or model switch.
- The only new dependency is `@playwright/test`, a dev dependency, and its install waits for the owner's OK.
- An excerpt is at most **12 lines**. A claim may use at most **3** different labels. The code budget stays **4,000 tokens**, labels not counted.
- A cited sentence is called "cited", never "verified".
- Text contrast is at least 4.5:1 in every theme. Components name no colours (`colourGuard.test.ts`).
- Never commit `docs/learning/`, `.mcp.json`, `.claude/`, `.eval-runs/`, `.superpowers/` or `.env`.
- Commits carry no AI attribution lines of any kind. No push, PR or merge without the owner's OK.
- Commands: backend from `backend/`: `uv run python -m pytest -q`, `uv run python -m mypy app eval`; `uv run ruff check backend` from the root. Frontend from `frontend/`: `npm run typecheck`, `npm run lint`, `npx vitest run`, `npm run build`. Never run `uv sync` or `npm ci` without asking.

## Review Focus

1. **Text such as `<|endoftext|>` in a repository file or a question.** tiktoken refuses it by default, so today that chat request fails. It must count as ordinary text. Pinned in Task 1.
2. **A file with form feeds or Unicode line separators.** Indexing numbers its lines differently from the code panel. Its citation may be stale, but must never be valid and open the wrong lines. Pinned in Task 7.
3. **Two answers in one conversation that both use `[E1]`.** Each button must open its own answer's lines. Pinned in Task 11.
4. **Switching project after an answer.** Its citations must still open files in the project the question was about. Pinned in Task 11.
5. **Selecting text on the cited lines.** Monaco paints line highlights on top of the selection (`monaco-editor/esm/vs/editor/browser/view.js:121-123`), so the selection is hidden there. With the new light-on-accent text it would also be unreadable. Pinned in Task 12.

## Where the owner is needed

| Pause | Before | What |
|---|---|---|
| A | Task 5 | Skim the 25 new questions |
| B | Task 11 | Decide what to show when most claims are unverified |
| C | Task 12 | OK to install Playwright |
| D | Task 14 | OK to download `qwen3:14b` (about 9.3 GB) |
| E | Task 14 | Judge 30 pairs |

Tasks 10 and 12 don't depend on the measurements and can be done while those run. Tasks 5, 8 and 14 need this machine's Ollama and run in the main session, not in a subagent. While a measurement runs, nothing else may use the GPU.

The work must survive a pause at any point: keep a ledger and a `RESUME.md` in `.superpowers/` (ignored by git), and have each implementer add a short line to its report file after every step. No work-in-progress commits.

---

### Task 1: Token counting and the context window

**Files:**
- Create: `backend/app/core/tokens.py`; Test: `backend/tests/core/test_tokens.py`
- Modify: `backend/app/chat/ollama_provider.py`, `backend/app/llm/factory.py` (`build_chat_provider`), `backend/app/dependencies/providers.py` (`build_edit_chat_provider`), `backend/app/context_assembly/service.py` (`_count_tokens`)
- Test: `backend/tests/llm/test_providers.py`, `backend/tests/context_assembly/test_service.py`

**Interfaces:**
- Produces:
  - `count_tokens(text: str) -> int` in `app/core/tokens.py`: cl100k, with `disallowed_special=()`. The encoding loads on first use and the outcome is cached. If it can't load (tiktoken downloads it once, and the machine may be offline), log one warning and estimate `len(text) // 3 + 1`.
  - In `ollama_provider.py`: `CONTEXT_WINDOWS = (8_192, 16_384, 32_768, 65_536, 131_072)`, `MIN_CHAT_ANSWER_TOKENS = 2_048`, `truncation_note(limit: int) -> str` (replaces `TRUNCATION_NOTE`, same wording), and `choose_window(prompt_tokens: int, min_answer_tokens: int) -> tuple[int, int]` returning `(num_ctx, num_predict)`.
  - `OllamaChatProvider(..., min_answer_tokens: int = MIN_CHAT_ANSWER_TOKENS)`; `build_chat_provider(..., min_answer_tokens: int = MIN_CHAT_ANSWER_TOKENS)`. Edit planning passes `MAX_OUTPUT_TOKENS`.

`choose_window`: the estimate is `prompt_tokens` plus 10%, rounded up (use integer arithmetic). Take the first window with `estimate + min_answer_tokens <= window`, or the last one if none fits. `num_predict = min(MAX_OUTPUT_TOKENS, window - estimate)`, but never below `min_answer_tokens`.

- [ ] **Step 1: Write the failing tests.**

```python
def test_special_token_text_counts_as_ordinary_text():
    assert count_tokens("a <|endoftext|> b") > 3

def test_estimates_when_the_encoding_cannot_load(monkeypatch):
    # tiktoken.get_encoding raises OSError; clear the cache before and after
    assert count_tokens("x" * 300) == 101

@pytest.mark.parametrize(("prompt", "least", "expected"), [
    (1_000, 2_048, (8_192, 4_096)),
    (4_700, 2_048, (8_192, 3_022)),     # estimate 5,170
    (5_600, 2_048, (16_384, 4_096)),    # 6,160 + 2,048 > 8,192
    (30_000, 4_096, (65_536, 4_096)),
    (200_000, 4_096, (131_072, 4_096)),
])
def test_choose_window(prompt, least, expected):
    assert choose_window(prompt, least) == expected
```

  In `test_providers.py`: change `test_ollama_chat_caps_the_answer_length` to expect options `{"num_ctx": 8192, "num_predict": 4096}`. Add `test_cut_off_note_states_the_real_limit` (a prompt of about 4,700 tokens, `done_reason="length"` → the note holds that call's `num_predict`, formatted with a comma) and `test_edit_planning_keeps_the_full_answer_room` (a provider built with `min_answer_tokens=4_096` and a 4,700-token prompt → `num_ctx == 16_384`). In the context assembly tests: `test_special_token_text_does_not_fail` (a result whose content holds `<|endoftext|>` assembles and is included).
- [ ] **Step 2: Run and see them fail.** `uv run python -m pytest tests/core/test_tokens.py tests/llm tests/context_assembly -q`
- [ ] **Step 3: Implement.** The provider counts the joined message contents plus 8 tokens per message for the chat template.
- [ ] **Step 4: Run and see them pass,** plus mypy and ruff.
- [ ] **Step 5: Commit.** `feat(chat): choose an Ollama context window that fits the prompt`

### Task 2: The overview lists only included files

**Files:** Modify `backend/app/context_assembly/service.py`; Test `backend/tests/context_assembly/test_service.py`

- [ ] **Step 1: Write the failing test** `test_overview_leaves_out_files_the_budget_cut`: the inputs of `test_oversized_file_does_not_block_later_smaller_file` → message 1 contains `small.py` and not `large.py`.
- [ ] **Step 2: Run and see it fail.**
- [ ] **Step 3: Build the overview from the groups that produced a block,** after the budget loop. The relevance shown stays the group's best score.
- [ ] **Step 4: Run and see it pass** (`tests/context_assembly`).
- [ ] **Step 5: Commit.** `fix(chat): list only files whose code is in the context`

### Task 3: Claims and labels

**Files:**
- Create: `backend/app/citations/__init__.py`, `backend/app/citations/models.py`, `backend/app/citations/claims.py`
- Test: `backend/tests/citations/__init__.py`, `backend/tests/citations/test_claims.py`

**Interfaces:**
- Produces, `models.py` (pydantic, except the enums, which are `StrEnum` with lower-case values):
  - `Excerpt`: `label: str`, `path: str` (POSIX), `start_line: int`, `end_line: int`, `text: str`
  - `CitationStatus`: `VALID`, `STALE`, `UNKNOWN`; `ClaimStatus`: `CITED`, `UNVERIFIED`; `UnverifiedReason`: `MISSING`, `TOO_BROAD`, `STALE`, `UNKNOWN`
  - `Claim`: `text: str`, `status: ClaimStatus`, `reason: UnverifiedReason | None = None`, `labels: list[str]`
  - `CitedExcerpt`: `path: str | None = None`, `start_line: int | None = None`, `end_line: int | None = None`, `status: CitationStatus`
  - `AnswerCitations`: `claims: list[Claim]`, `excerpts: dict[str, CitedExcerpt]`
- Produces, `claims.py`:
  - `LABELS = re.compile(r"\[E\d{1,3}(?:\s*[,–-]\s*E\d{1,3})*\]")`
  - `labels_in(text: str) -> list[str]`: distinct, in order, ranges expanded, leading zeros dropped. A backwards range gives its two ends.
  - `Sentence` (frozen dataclass): `text: str`, `is_claim: bool`, `labels: list[str]`
  - `split_sentences(answer: str) -> list[Sentence]`: each `text` is an exact piece of the answer.
  - `without_labels(answer: str) -> str`: removes each label group, its wrapping backticks and the spaces before it.

How `split_sentences` works, in order:
1. Drop fenced blocks, using the same pattern as `MarkdownMessage.tsx` (```` ```(\w+)?\n([\s\S]*?)``` ````, `re.ASCII`), so what the app shows as code is never a claim.
2. Per line: skip blank lines, headings (`#{1,6} `) and lines that are only `**…**` or `__…__` with an optional colon. Skip past a list marker (`-`, `*`, `+`, `1.`, `1)`).
3. Replace the inside of code spans with same-length filler, so their dots don't split.
4. Split after `.`, `!` or `?`, plus any closing `*`, `_`, `)`, `"` or `'`, plus any label groups that follow. A split needs whitespace and then an upper-case letter, a backtick, `*`, `_`, `"` or `(`. No split after `e.g.`, `i.e.`, `etc.`, `vs.`, `cf.` or `approx.`.
5. A sentence is a claim when a code span in it, with label groups removed, still contains a letter.

- [ ] **Step 1: Write the failing tests.**

```python
@pytest.mark.parametrize(("text", "labels"), [
    ("a [E3].", ["E3"]),
    ("a [E3][E5]", ["E3", "E5"]),
    ("a [E3, E5] b [E3]", ["E3", "E5"]),
    ("a [E3-E5]", ["E3", "E4", "E5"]),
    ("a [E3–E5]", ["E3", "E4", "E5"]),
    ("a [E5-E3]", ["E5", "E3"]),
    ("a `[E07]`", ["E7"]),
    ("E7 (E7) [e7] [E] [E1234]", []),
])
def test_labels_in(text, labels): ...

@pytest.mark.parametrize(("answer", "claims"), [
    ("It searches first. `ChatService` calls it [E1].", ["`ChatService` calls it [E1]."]),
    ("`A` runs. [E1] `B` stops [E2].", ["`A` runs. [E1]", "`B` stops [E2]."]),
    ("See `app/service.py` e.g. `Foo`. Done.", ["See `app/service.py` e.g. `Foo`."]),
    ("1. **`Foo`**: starts. Then `Bar` ends.", ["**`Foo`**: starts.", "Then `Bar` ends."]),
    ("`ChatService` does three things:\n- one\n- `two`", ["`ChatService` does three things:", "`two`"]),
    ("## `Heading`\n**`Bold line`:**\n```python\n`x`\n```\n", []),
    ("It ran `[E7]` and returned `200`.", []),
])
def test_claims(answer, claims):
    found = split_sentences(answer)
    assert [s.text for s in found if s.is_claim] == claims
    assert all(s.text in answer for s in found)

def test_without_labels():
    assert without_labels("`A` runs [E1, E2]. Ok `[E12]`.") == "`A` runs. Ok."
```

  Also `test_label_after_a_sentence_belongs_to_it`: for the second case, the first claim's labels are `["E1"]` and the second's `["E2"]`.
- [ ] **Step 2: Run and see them fail.** `uv run python -m pytest tests/citations -q`
- [ ] **Step 3: Implement** both files.
- [ ] **Step 4: Run and see them pass,** plus mypy and ruff.
- [ ] **Step 5: Commit.** `feat(citations): split answers into claims and read their labels`

### Task 4: Measuring claims, and a larger held-out set

**Files:**
- Modify: `backend/eval/answer_quality.py`, `backend/eval/answers.py`, `backend/eval/holdout.py`, `backend/eval/runs.py`
- Test: `backend/tests/eval/test_answer_quality.py`, `backend/tests/eval/test_benchmarks.py`, `backend/tests/eval/test_runs.py`

**Interfaces:**
- Consumes: `split_sentences`, `without_labels`, `AnswerCitations` (Task 3).
- Produces:
  - `score_answer(case, answer, repository, seconds=0.0, citations: AnswerCitations | None = None)`. Every existing score uses `without_labels(answer)`; `AnswerScore.answer` keeps the original.
  - New `AnswerScore` fields: `sentences: int`, `claim_count: int`, `claims: list[dict[str, object]]` and `excerpts: dict[str, dict[str, object]]` (JSON dumps of `citations`, empty without it), `file_coverage_with_citations: float | None` (a valid excerpt's path counts as citing that file). New property `coverage_with_citations`.
  - New `summarize_scores` keys: `claims_per_answer`, `claim_sentences` (claims ÷ sentences, over all answers), `coverage_with_citations`, and, only when citations were given, `cited_claims`, `unverified_missing`, `unverified_too_broad`, `unverified_stale`, `unverified_unknown` (each ÷ all claims). A share with nothing to divide by is `None`.
  - `HOLDOUT_ORIGINAL_COUNT = 15` in `holdout.py`. A `--set holdout` run adds `coverage_original_15`.
  - `default_run_path` adds a second until the name is free, so two runs never overwrite each other.

- [ ] **Step 1: Write the failing tests:**
  - `test_labels_do_not_change_scores`: the full-answer case with ` [E12]` and `` `[E12]` `` added scores the same, with `invented == 0`.
  - `test_cited_file_counts_only_in_the_second_coverage`: an answer that never names the file but has a valid excerpt from it → `file_coverage == 0.0`, `file_coverage_with_citations == 1.0`.
  - `test_summary_counts_claims`: two answers with 3 claims in 4 sentences (1 cited, 1 missing, 1 stale) → `claims_per_answer == 1.5`, `claim_sentences == 0.75`, `cited_claims == pytest.approx(1 / 3)`.
  - `test_run_paths_never_collide`: same `now`, first file exists → the second name is one second later.
  - `test_holdout_has_40_questions`, and no question appears twice.
- [ ] **Step 2: Run and see them fail.** `uv run python -m pytest tests/eval -q`
- [ ] **Step 3: Implement the scoring,** and print the new numbers on a second summary line.
- [ ] **Step 4: Write the 25 questions,** appended after the original 15, which stay untouched. Each has expected files that exist at `v1.4.0` and two or three concepts the code really shows. Write them from the code, without asking RIP. No file may already be expected by a question in `BENCHMARKS`. Take about 15 from the backend and 10 from the frontend. Areas to draw from: staged-change checks and their hook, saved eval runs, the MCP connection commands, the scan cache, signed project state, the model configuration file, validation commands, `.gitignore` handling, the legacy `LOC_` settings, theme switching, the project switcher and recent projects, loading long files in the code panel, the "Open in editor" link, the colour guard, API error display.
- [ ] **Step 5: Run and see everything pass,** plus mypy and ruff.
- [ ] **Step 6: Commit.** `feat(eval): count claims and grow the held-out set to 40 questions`

### Task 5: Baseline on `qwen3:8b` (main session)

**Pause A first:** link the 25 questions for the owner and wait for their OK.

**Files:** `.eval-runs/sprint-18/` (ignored by git): `snapshot/`, `models-8b.json`, one JSON per run, `log.md`

- [ ] **Step 1: Make the frozen copy.** Extract `git archive v1.4.0` into `snapshot/`, then open and index it with RIP's own `get_project_service().open_project(root)` and `get_indexing_service().index_repository(root)`. Expect 0 failed files.
- [ ] **Step 2: Write `models-8b.json`:** Ollama, `qwen3:8b`, `"think": false` on `chat.answer`, embedding `nomic-embed-text`. Use it through `RIP_MODEL_CONFIG_PATH`, so the owner's own configuration isn't touched.
- [ ] **Step 3: Check the window.** After one question, `ollama ps` should show a context of 8192 and `100% GPU`. If it doesn't, write down what else was loaded (the embedding model shares the memory).
- [ ] **Step 4: Thinking check.** Run the 34 tuning questions once with `"think": true`. If any answer ends with the cut-off note, set `MIN_CHAT_ANSWER_TOKENS = 4_096`, update Task 1's tests and commit that before going on.
- [ ] **Step 5: Baseline.** Run `python -m eval.answers` twice on `--set tuning` and twice on `--set holdout`, each with `--json .eval-runs/sprint-18/baseline-8b-<set>-<n>.json`. Add a line to `log.md` after each run: command, commit, coverage, claims per answer, seconds. That is the checkpoint if the work is interrupted.

### Task 6: Labelled excerpts in the prompt

**Files:**
- Create: `backend/app/citations/excerpts.py`; Test: `backend/tests/citations/test_excerpts.py`
- Modify: `backend/app/context_assembly/models.py`, `backend/app/context_assembly/service.py`; Test: `backend/tests/context_assembly/test_service.py`

**Interfaces:**
- Produces:
  - `MAX_EXCERPT_LINES = 12`, `MIN_EXCERPT_LINES = 4`
  - `Piece` (frozen dataclass): `shown: str` (as in the prompt, blank edge lines included), `text: str` (without them), `start_line: int`, `end_line: int` (the range of `text`)
  - `split_excerpts(content: str, start_line: int) -> list[Piece]`
  - `ContextAssemblyResponse.excerpts: list[Excerpt] = []`

How `split_excerpts` cuts: count up to 12 lines from the first non-blank line. If lines remain, move the cut back to the last good place that leaves at least 4 lines; with no good place, cut at 12. A good place is next to a blank line, or before a line that starts a definition (a decorator, `def`, `async def`, `class`, `export`, `function`, `const`, or a Markdown heading), but never right after a decorator. Blank lines around a cut belong to the piece before it and don't count towards 12. Content that is all blank gives no pieces.

In `assemble`, the budget loop works exactly as now, on text without labels. Only then is each included chunk written as `[E<n>]\n<shown>` pieces, numbered across the whole prompt. An all-blank chunk is left out.

The first instruction wording, added after "Wrap file paths and code names in backticks.":

> - The code is split into excerpts, each starting with a label such as [E1]. End every sentence that names a file or code with the label of the excerpt it comes from, for example: `main` starts the server [E3].

- [ ] **Step 1: Write the failing tests.**
  - `test_pieces_rebuild_the_content`: for a 60-line function, a 100-line file without blank lines, content starting and ending with blank lines, and one line: `"\n".join(p.shown for p in pieces) == content`, and every `end_line - start_line + 1 <= 12`.
  - `test_ranges_match_the_file`: for each piece, `lines[p.start_line - first : p.end_line - first + 1] == p.text.split("\n")`.
  - `test_cuts_at_a_blank_line`: 8 lines, a blank line, 8 lines, `start_line=10` → ranges `(10, 17)` and `(19, 26)`.
  - `test_never_separates_a_decorator_from_its_function`.
  - `test_no_blank_line_cuts_at_12`: 30 plain lines → 12, 12 and 6.
  - `test_blank_content_has_no_pieces`.
  - Assembly: `test_excerpts_are_labelled_in_order` (two files → `[E1]`, `[E2]`, … in prompt order; each response excerpt's `text` is in the prompt right after its label; paths are POSIX), `test_labels_do_not_use_the_code_budget` (same files included as with a budget that exactly fits the unlabelled block), `test_no_context_has_no_excerpts`. The two existing budget tests measure the context with `without_labels`.
- [ ] **Step 2: Run and see them fail.** `uv run python -m pytest tests/citations tests/context_assembly -q`
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run and see them pass,** plus mypy and ruff.
- [ ] **Step 5: Commit.** `feat(chat): show the model code in labelled excerpts`

### Task 7: Check every answer, in REST and the stream

**Files:**
- Create: `backend/app/citations/checker.py`; Test: `backend/tests/citations/test_checker.py`
- Modify: `backend/app/chat/models.py`, `backend/app/chat/service.py`, `backend/app/chat/schemas.py`, `backend/app/api/routes/chat.py`, `backend/app/dependencies/providers.py`, `backend/eval/answer_quality.py` (`evaluate_answers` passes `response.citations`)
- Test: `backend/tests/chat/test_service.py`, `backend/tests/chat/test_stream_api.py`, `backend/tests/chat/test_chat.py`, `backend/tests/api/test_workflows.py`

**Interfaces:**
- Consumes: Task 3's models and `split_sentences`; `ContextAssemblyResponse.excerpts` (Task 6).
- Produces:
  - `MAX_LABELS_PER_CLAIM = 3`
  - `CitationChecker(open_workspace: Callable[[str | Path], RepositoryWorkspace])` with `check(answer: str, excerpts: Sequence[Excerpt], root_directory: str | None) -> AnswerCitations`
  - `with_paths(answer: str, citations: AnswerCitations) -> str`: outside fenced code, a label group becomes `[path:start-end]` per known label (`[path:12]` for one line). Unknown labels stay as written.
  - `ChatResponse.citations: AnswerCitations | None = None` (domain and API models); `ChatChunk.citations: AnswerCitations | None = None`
  - `ChatService(retrieval_service, context_assembly, chat_provider, citation_checker)`: required, so no answer can go unchecked by accident.
  - SSE event `citations`, after the last text event. Its data is the JSON of `AnswerCitations`.

Rules:
- A citation is `valid` when `workspace.read_file(path, start_line, end_line)` returns the same lines as `Excerpt.text`, line endings ignored. Any `WorkspaceError` or `OSError` makes it `stale`, including a project that can't be opened. Each excerpt is read at most once, and only if cited.
- A claim with more than 3 labels is `too_broad`. Otherwise one `valid` label makes it `cited`; failing that the reason is `stale` if any label is stale, `unknown` if there are only unknown ones, `missing` if there are none.
- `excerpts` in the result holds every label used outside fenced code, on claims or not.
- `ChatService.chat` returns `content` with `\r\n` and `\r` turned into `\n`. `stream` passes the provider's chunks through, then yields `ChatChunk(content="", is_final=True, citations=...)`, unless the answer was empty. The route turns that chunk into the event and sends no text for it.

- [ ] **Step 1: Write the failing tests.** `test_checker.py`, with real files in `tmp_path` registered as a project the way `tests/mcp_server/test_server.py` does:
  - valid, and still valid after an edit elsewhere in the file that moves no lines;
  - stale after a line is added above, after the file is deleted, and with an opener that raises `WorkspaceError`;
  - valid for a `\r\n` file;
  - **Review Focus 2:** a file whose text has `\f` and ` ` before the function, chunked with `RepositoryChunker`, split and checked: every citation that comes out valid has `text` equal to the lines `read_file` returns for its range;
  - each reason, including `[E1-E4]` → `too_broad` even when all four are valid;
  - one valid and one unknown label → `cited`, with both in `labels`;
  - a label on a sentence with no code appears in `excerpts` and not in `claims`;
  - `with_paths("`A` runs [E1, E9].", ...)` → ``"`A` runs [a.py:1-3][E9]."``.

  Service and API: `test_stream_ends_with_citations` (three chunks, the last final, empty and carrying citations); `test_empty_answer_has_no_citations`; `test_stream_sends_citations_event_last`; `test_chat_returns_citations`; with no root directory, a claim is `unverified` with reason `missing`.
- [ ] **Step 2: Run and see them fail.** `uv run python -m pytest tests/citations tests/chat tests/api -q`
- [ ] **Step 3: Implement,** wire `CitationChecker(get_workspace_opener())` into `get_chat_service`, and add the event to the stream route's description and example.
- [ ] **Step 4: Run the whole backend suite,** mypy and ruff.
- [ ] **Step 5: Commit.** `feat(chat): check the citations of every answer`

### Task 8: Choose the wording and take the first measurement (main session)

**Files:** Modify `_INSTRUCTION_WITH_CONTEXT` and its comment in `backend/app/context_assembly/service.py`; add to `.eval-runs/sprint-18/`

Wordings to try, in order. Stop early if one reaches 80% of claims cited on the tuning set and passes the checks in Step 1:
1. Task 6's wording.
2. Wording 1, plus this under "Rules": "A sentence that names code without a label will be marked unverified."
3. Wording 1, plus this at the end of the context message: "Remember: end every sentence that names a file or code with its excerpt label, such as [E3]."

- [ ] **Step 1: Run each wording twice on the tuning set.** Keep the one with the highest `cited_claims` whose coverage and claims per answer are not below the baseline, and whose invented names and refusals are not above it, by more than noise (the gap between two runs of one version).
- [ ] **Step 2: Run the chosen wording twice on the held-out set.** If it fails the same checks there, try the next best. If all three do, stop and bring the numbers to the owner.
- [ ] **Step 3: Read 10 answers** for what the numbers miss, such as labels on their own line or the same label on every sentence. Note it in `log.md`.
- [ ] **Step 4: Commit** the chosen wording. `feat(chat): ask for a citation on every sentence that names code`
- [ ] **Step 5: Pause B.** Show the owner the share of claims cited, the reasons, how many answers have fewer than half their claims cited, and two example answers. Ask what to show in those answers. The proposal is to list the files and line ranges the model was shown. Record the decision in the design document.

### Task 9: MCP `answer_question`

**Files:** Modify `backend/app/mcp_server/server.py`, `backend/app/mcp_server/models.py`, `backend/app/mcp_server/__main__.py`; Test `backend/tests/mcp_server/test_server.py`

**Interfaces:**
- Consumes: `ChatService.chat`, `with_paths`, `AnswerCitations`.
- Produces: `build_server(..., chat_service: Callable[[], ChatService] | None = None)`, with the tool registered only when it is given; `__main__` passes `get_chat_service`. Tool `answer_question(question: str) -> AnsweredQuestion`, annotated `_READ_ONLY`. `AnsweredQuestion`: `answer: str` (through `with_paths`), `citations: AnswerCitations | None`, `index: FreshnessResult | None`.

- [ ] **Step 1: Write the failing tests:**
  - `test_answer_question_returns_paths_and_claims` (fake chat service; the text holds `[a.py:1-3]`, the structured result holds the claim);
  - `test_answer_question_refreshes_first` (modelled on `test_mcp_search_semantic_refreshes_first`);
  - `test_answer_question_uses_the_current_chat_service` (the function is called on every tool call);
  - `test_answer_question_errors_are_tool_errors` (`ChatProviderError` and `ModelConfigurationError` keep their message; a blank question says "Ask a question.");
  - the stdio test's expected tools gain `answer_question`.
- [ ] **Step 2: Run and see them fail.** `uv run python -m pytest tests/mcp_server -q`
- [ ] **Step 3: Implement.** `_call` also turns `ChatException` and `ModelConfigurationError` into tool errors. The tool's description says the configured chat model answers, that it can take a minute or more, and that "cited" means the lines were shown and still exist, not that they prove the sentence. Add one line to `INSTRUCTIONS`.
- [ ] **Step 4: Run and see them pass,** plus mypy and ruff.
- [ ] **Step 5: Commit.** `feat(mcp): answer questions with checked citations`

### Task 10: The code panel highlights a range

**Files:** Modify `frontend/src/stores/uiStore.ts`, `frontend/src/features/code/CodePanel.tsx`, `frontend/src/features/code/MonacoView.tsx`; Test `frontend/src/features/code/CodePanel.test.tsx`

**Interfaces:**
- Produces: `CodeTarget.endLine?: number | null`; `MonacoViewProps.revealEndLine: number | null`. The highlight runs from `revealLine` to `revealEndLine`, cut to the loaded lines. The view still centres on `revealLine`, and "Open in editor" still uses the first line.

- [ ] **Step 1: Write the failing tests** (Monaco is mocked there already): a target `{line: 40, endLine: 51}` passes `revealLine=40`, `revealEndLine=51`, and the editor link ends in `:40`; a target without `endLine` passes `revealEndLine=null`; an `endLine` before `line` passes `null`.
- [ ] **Step 2: Run and see them fail.** `npx vitest run src/features/code`
- [ ] **Step 3: Implement.** The decoration is `TARGET_LINE` over `new Range(first, 1, last, 1)`.
- [ ] **Step 4: Run and see them pass,** plus typecheck and lint.
- [ ] **Step 5: Commit.** `feat(code-panel): highlight a range of lines`

### Task 11: Citations in the chat page

**Pause B must be answered.**

**Files:**
- Create: `frontend/src/features/chat/citations.ts`, `frontend/src/features/chat/CitationMarks.tsx`; Test: `frontend/src/features/chat/citations.test.ts`
- Modify: `frontend/src/types/api.ts`, `frontend/src/stores/chatStore.ts`, `frontend/src/features/chat/MarkdownMessage.tsx`, `frontend/src/features/chat/ChatPage.tsx`
- Test: `frontend/src/features/chat/MarkdownMessage.test.tsx`, `frontend/src/features/chat/ChatPage.test.tsx`

**Interfaces:**
- Consumes: the `citations` event (Task 7), `CodeTarget.endLine` (Task 10).
- Produces:
  - `types/api.ts`: `Claim`, `CitedExcerpt` and `AnswerCitations`, the shapes of Task 3's models.
  - `ChatMessage` gains `rootDirectory?: string | null` and `citations?: AnswerCitations`. `startAssistantMessage(rootDirectory: string | null): string`; `setAssistantCitations(id: string, citations: AnswerCitations): void`.
  - `citations.ts`: `LABELS` (the pattern from Task 3), `labelsIn(text: string): string[]`, `markUnverified(content: string, citations: AnswerCitations): string`, `withPaths(content: string, citations: AnswerCitations): string`.
  - `MarkdownMessage({ content, citations, onOpenExcerpt })`; `onOpenExcerpt(excerpt: CitedExcerpt): void`. The two new props are optional, so other uses render as today.

How it renders: `markUnverified` finds each claim's `text` by searching forward from the last match and puts `<claim index>` after each unverified one. `MarkdownMessage` turns label groups and those marks into elements where it renders plain text, after emphasis, so bold text around a label still works. A code span that is only a label group renders as the label. Code blocks are left alone.

Exact copy:

| Where | Text |
|---|---|
| Button | `service.py:49` |
| Button name and tooltip | `Open backend/app/chat/service.py, lines 49 to 60` (`line 49` for one line) |
| Stale button | adds the word `changed`; its name and tooltip add `. These lines no longer match the file.` |
| Marker | warning icon and `unverified` |
| Marker tooltip, `missing` | `No citation for this sentence.` |
| Marker tooltip, `too_broad` | `Cites too much code to check quickly.` |
| Marker tooltip, `stale` | `The cited lines no longer match the file.` |
| Marker tooltip, `unknown` | `Cites code the model was not shown.` |
| Summary | `2 of 3 claims cite code` |
| Stopped or failed | `This answer did not finish, so its citations were not checked.` |

- [ ] **Step 1: Write the failing tests.**
  - `citations.test.ts`: the `labels_in` cases of Task 3; `withPaths` gives ``"`A` runs (a.py:1-3)."``; `markUnverified` marks the second of two identical sentences when only that one is unverified, and works after an emoji.
  - `MarkdownMessage.test.tsx`: before `citations`, `[E7]` is muted text and not a button; after, a button with the exact name above; `[E3-E5]` gives three buttons; an unknown label is not a button; a label inside `**bold**` and one in backticks both work; a fenced `[E7]` stays as written; each marker tooltip.
  - `ChatPage.test.tsx`: the event adds buttons and the summary; an answer with no claims has no summary; stopping shows the "did not finish" line; copying gives paths.
  - **Review Focus 3:** two answers both use `[E1]` for different files → each button calls `openFile` with its own path.
  - **Review Focus 4:** change `activeProject` after the answer, then click → `openFile` gets the original `rootDirectory`.
- [ ] **Step 2: Run and see them fail.** `npx vitest run src/features/chat`
- [ ] **Step 3: Implement.** The "did not finish" line shows for an assistant message that has content, no citations, and isn't the one streaming.
- [ ] **Step 4: Build what Pause B decided.** If it is the proposed list: `AnswerCitations` gains `shown: list[ShownRange]` (`path`, `start_line`, `end_line`, adjacent excerpts merged) in Python and TypeScript. The chat page shows it under the heading "Code the model was shown", each entry a button, when fewer than half of the claims are cited. Test both sides of one half, and the merging. If it is nothing, skip this step.
- [ ] **Step 5: Run the whole frontend suite,** typecheck, lint and build.
- [ ] **Step 6: Try it in the app** with a real question, in all four themes and at a narrow width. Check keyboard focus on the buttons.
- [ ] **Step 7: Commit.** `feat(chat): link each claim to the lines it came from`

### Task 12: Visible states, checked in a real browser

**Pause C first:** ask before `npm install -D @playwright/test`. Don't run `playwright install`; the installed Chrome is used.

**Files:**
- Create: `frontend/rendered.html`, `frontend/src/rendered/states.tsx`, `frontend/rendered/states.rendered.ts`, `frontend/playwright.config.ts`, `frontend/src/features/editing/DiffView.tsx` (moved out of `EditingPage.tsx`, unchanged)
- Modify: `frontend/package.json`, `frontend/package-lock.json`, `frontend/tsconfig.node.json`, `.gitignore` (`frontend/test-results/`), `.github/workflows/` (the frontend job)
- Modify: `frontend/src/assets/styles.css`, `frontend/src/theme/tokens.ts`, `frontend/src/theme/tokens.test.ts`, `frontend/src/features/code/monacoTheme.ts`, `frontend/src/features/code/monacoTheme.test.ts`

**Interfaces:**
- Produces: `npm run test:rendered` → `playwright test`, with `channel: "chrome"`, `testMatch: "*.rendered.ts"`, and Vite started on port 4179 (strict). Vite builds only `index.html`, so the page never ships.
- `COLOR_TOKENS` loses `selection`.

The page shows `MonacoView` with 30 lines and a cited range of lines 10 to 15, and `DiffView` with an added and a removed line. The theme comes from `?theme=`.

- [ ] **Step 1: Write the rendered checks,** one set per theme, reading pixels from screenshots:
  - a selection on plain code, on the cited lines, on an added line and on a removed line is at least 3:1 against the same line unselected;
  - selected text is at least 4.5:1 on the selection in each of those places (compare the two computed colours, and check the selection's drawn pixel is the accent colour);
  - the bar beside lines 10 and 15 is at least 3:1 against the gutter, and there is none beside line 16;
  - the added line starts with `+` and the removed line with `-`, each at least 4.5:1.
- [ ] **Step 2: Run and see the selection checks fail** in all four themes, and the cited-lines one for a second reason: the highlight covers the selection. `npm run test:rendered`
- [ ] **Step 3: Update the colour tests.** `tokens.test.ts`: drop the `selection` pair and add `selection stands apart`: accent is at least 3:1 against `code-background`, `surface-raised`, `diff-add/20 code-background` and `diff-remove/20 code-background` in every theme. `monacoTheme.test.ts`: both selection keys are the accent, and `accent-foreground` is at least 4.5:1 on them.
- [ ] **Step 4: Implement.**
  - `::selection` and `.selected-code` use `accent` behind `accent-foreground`; both Monaco selection keys use `accent`; remove `--color-selection` from all four themes and fix the comments that describe it.
  - Draw the selection above line highlights but under the text: `isolation: isolate` on `.monaco-editor .lines-content .view-overlays`, and `z-index: 1` on `.cslr` inside it.
- [ ] **Step 5: Run and see everything pass:** `npm run test:rendered`, the whole Vitest suite, typecheck, lint and build. Check that `dist/` holds no `rendered.html`.
- [ ] **Step 6: Add the CI step** `npm run test:rendered` after Vitest.
- [ ] **Step 7: Commit.** `feat(ui): make the selection visible in every theme, checked in a browser`

### Task 13: The support sample

**Files:**
- Create: `backend/eval/citations.py`; Test: `backend/tests/eval/test_citations.py`
- Modify: `backend/eval/runs.py` (`EvalKind`), `backend/app/system/eval_runs.py` (`KINDS`, `_RUN_FILE`), `frontend/src/types/api.ts`, `frontend/src/features/settings/AccuracySection.tsx`
- Test: `backend/tests/api/test_eval_runs_api.py`, `frontend/src/features/settings/SettingsPage.test.tsx`

**Interfaces:**
- Consumes: `claims` and `excerpts` in the JSON that `eval.answers` saves (Task 4).
- Produces: `python -m eval.citations <command> --dir .eval-runs/sprint-18/support`
  - `sample --answers <run.json> [--answers …] --root <snapshot>`: `SAMPLE_PER_MODEL = 50` cited claims per run file, seed 18. Writes `sample.json`: `id`, `model`, `question`, `claim` (labels removed), and `code` (path, range and text of each valid excerpt, read from the snapshot). Fewer than 50 available: takes all and says so. Won't overwrite an existing sample.
  - `label`: shows the owner `OWNER_PER_MODEL = 15` per model (seed 18), one at a time, without the model name or Claude's label. `y` supports, `n` does not, `q` stops. Writes `owner.json` after every answer and resumes from it.
  - `report`: reads `sample.json`, `claude.json` and `owner.json` (both `{id: "supports" | "does_not_support"}`). Prints, per model, the share that does not support its claim, and the disagreement over all 30. With more than `MAX_DISAGREEMENTS = 6`, prints `Not published: …` and saves nothing. Otherwise saves one run of kind `citations` per model with `unsupported`, `labelled`, `owner_checked` and `owner_disagreed`. Missing labels are an error that says how many.
- Accuracy section: `answers` gains "Claims cited" (`cited_claims`, percent) and "Claims per answer" (decimal). The new kind "Citations" shows "Not supported by the cited code" (percent), "Labelled by Claude", "Checked by a person" and "Disagreed" (counts).

- [ ] **Step 1: Write the failing tests:** the same seed gives the same sample; only cited claims are drawn; stale excerpts are left out of `code`; `label` resumes after `q` and its output never contains Claude's labels (with `claude.json` present); `report` with 6 disagreements saves two runs, with 7 saves none; the API returns the `citations` kind last; Settings shows both new blocks.
- [ ] **Step 2: Run and see them fail.**
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run and see them pass,** plus mypy, ruff, typecheck and lint.
- [ ] **Step 5: Commit.** `feat(eval): measure how often cited code supports its claim`

### Task 14: Final numbers on both models (main session)

**Pause D first:** ask before `ollama pull qwen3:14b`. Check that the app's model folder and `OLLAMA_MODELS` both point to the owner's models folder, not the system drive.

- [ ] **Step 1: 8B final.** If nothing in the chat pipeline changed since Task 8, its held-out runs stand. Otherwise run twice more.
- [ ] **Step 2: 14B.** With `models-14b.json`: the baseline twice on the held-out set from a temporary worktree at the last commit before Task 6, then the final version twice. Expect 40 minutes or more per run. Log each in `log.md`.
- [ ] **Step 3: Draw the sample** from the first final held-out run of each model.
- [ ] **Step 4: Claude labels all 100** into `claude.json`, from the sentence and the code only. Partly supported counts as `does_not_support`.
- [ ] **Step 5: Pause E.** Give the owner the one `label` command to run. 30 pairs, about 10 to 15 minutes, can be split up.
- [ ] **Step 6: Run `report`** and check every exit criterion in the design against the numbers. Bring any that fails to the owner.

### Task 15: Documentation

**Files:**
- Create: `docs/adr/adr-0024-line-citations.md`, `docs/sprints/sprint-18.md` (from `TEMPLATE.md`)
- Modify: `docs/adr/README.md`, `docs/architecture/backend/chat.md` (pipeline, the stream event, the context window, "Measuring Answer Quality" round 4), `docs/architecture/backend/mcp-server.md`, `docs/architecture/backend/models.md` (the window), `docs/architecture/frontend/overview.md`, `docs/development/validation.md` (rendered checks), `docs/roadmap/README.md`, `README.md`

- [ ] **Step 1: Write them.**
  - The ADR records the excerpt format, what the check does and doesn't prove, the 12-line and three-label limits, and the chosen window.
  - Round 4 gives both models' numbers with both runs each, says Claude labelled the support sample, and gives the owner's disagreement.
  - Say that the held-out set is now 40 questions, so earlier retrieval and coverage numbers compare only with the original 15.
- [ ] **Step 2: Run every check once more:** backend tests, mypy, ruff; frontend typecheck, lint, Vitest, rendered checks, build.
- [ ] **Step 3: Commit.** `docs: Sprint 18 freeze report, ADR-0024 and citation docs`

The v1.5.0 release follows [the release process](../../development/release-process.md) once the owner asks for it.
