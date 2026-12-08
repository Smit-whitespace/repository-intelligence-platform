# Chat Subsystem

> **Status:** Complete
> **Sprint Introduced:** Sprint 6
> **Last Updated:** Sprint 18
> **Reading Time:** 8 minutes
> **Audience:** Backend contributors
> **Prerequisites:** [Retrieval](retrieval.md)
> **Related ADRs:** ADR-0012, ADR-0017, ADR-0024
> **Related APIs:** `POST /chat`, `GET /chat/stream`
> **Next Reading:** [Editing](editing.md)

---

## Executive Summary

The Chat subsystem provides repository-aware conversational AI. It retrieves semantically relevant content from the indexed repository, assembles it into a prompt with retrieved context, and generates responses via a local LLM. Chat never indexes — it only retrieves.

---

## Responsibilities

- Query-based semantic retrieval (via `RetrievalService`)
- Context assembly (retrieved content → structured prompt)
- LLM interaction (text generation and streaming via `ChatProvider`)
- Conversation state management

---

## Ownership Boundaries

| Owned | Not Owned |
|-------|-----------|
| Conversational AI | Repository indexing |
| Context assembly integration | Embedding generation |
| Prompt construction | Vector storage |
| LLM interaction | Repository scanning |
| Streaming responses | Filesystem writes |
| — | Vector search (delegated to Retrieval) |

---

## Architecture

```mermaid
graph LR
    USER["User Query"] --> CS["ChatService"]
    CS --> RS["RetrievalService"]
    RS --> VS[("Vector Store")]
    RS --> CS
    CS --> CA["ContextAssembly"]
    CA --> PROMPT["ChatPrompt"]
    PROMPT --> LLM["ChatProvider (Ollama)"]
    LLM --> RESPONSE["Response / Stream"]
```

---

## Lifecycle: Chat Request

```mermaid
sequenceDiagram
    participant API
    participant FR as IndexFreshness
    participant CS as ChatService
    participant RS as RetrievalService
    participant CA as ContextAssembly
    participant LLM as ChatProvider
    participant CK as CitationChecker

    API->>FR: refresh(root) (at the route, before ChatService)
    FR-->>API: FreshnessResult
    API->>CS: chat(ChatRequest)
    CS->>RS: search(SearchQuery)
    RS-->>CS: SearchResponse
    CS->>CA: assemble(ContextAssemblyRequest)
    CA-->>CS: ContextAssemblyResponse (prompt and labelled excerpts)
    CS->>LLM: generate(prompt)
    LLM-->>CS: ChatResponse
    CS->>CK: check(answer, excerpts, root)
    CK-->>CS: AnswerCitations
    CS-->>API: ChatResponse (content and citations)
```

The freshness step belongs to the route, not to `ChatService`: `POST /chat` and `GET /chat/stream` first call `IndexFreshness.refresh` (ADR-0022), which updates the files changed since indexing for at most `RIP_INDEXING_REFRESH_SECONDS` and finishes the rest in a background thread. The result is returned with the answer (the `index` field of the `POST /chat` response), including a note when files could not be included. `ChatService` itself still never indexes.

`GET /chat/stream` sends named server-sent events before the answer's own events: `index-progress` (`{"files": n}`, when files changed, before the update starts), `index` (the `FreshnessResult`, except when the index is up to date, not built or incompatible), and `error` (`{"status", "detail"}`) when the chat fails after the stream has started and an HTTP status is no longer possible. After the last text event comes one `citations` event with the same JSON as the `citations` field of `POST /chat` (see below); it is left out when the answer is empty or the check could not run, and never arrives when the stream is cut short.

---

## Citations

Every sentence of an answer that names code should end in a link to the few lines it came from. RIP checks the link; it does not check the sentence. Terms used here: an **excerpt** is a piece of retrieved code of at most 12 lines that the model was shown under a label such as `[E7]`; a **claim** is a sentence that names code in backticks; a claim is **cited** when one of its labels points at lines the model was shown and the file still has. Decision and reasons: [ADR-0024](../../adr/adr-0024-line-citations.md).

### Excerpts (`app/citations/excerpts.py`)

`DefaultContextAssembly` chooses the same code as before (the 4,000-token budget is unchanged) and then splits each included chunk into excerpts, labelled `E1`, `E2`, ... in the order shown:

```
File: backend/app/chat/service.py

[E7]
    def chat(
        self,
        request: ChatRequest,
...
```

- At most 12 lines. A cut falls on a blank line or before the start of a definition (`def`, `class`, a decorator, `export`, a heading) when that leaves a piece of at least 4 lines, and otherwise after 12 lines. The recorded line range leaves out blank lines at the ends.
- The label is only `[E7]`. RIP keeps the path and line range, and returns the excerpts in `ContextAssemblyResponse.excerpts`. Labels are added after the budget is spent, so they never take room from the code.
- The instruction asks the model to end every sentence that names a file or code with its excerpt's label, and a reminder after the code asks again (`_REMINDER` in `app/context_assembly/service.py`). The overview at the top of the context lists only files whose code is included.
- Excerpts are cut when the answer is prepared, so existing indexes need no change.

### Claims (`app/citations/claims.py`)

The finished answer, with line breaks as `\n`, is split into sentences. Code blocks and headings are skipped (a line that is all bold counts as a heading). Every other line, list items included, is at least one sentence; a line splits after `.`, `!` or `?` followed by a space and a new sentence (one that starts with a capital letter of any alphabet, a backtick, a quote, a bracket or an emphasis mark), never inside backticks or after an abbreviation such as "e.g.". A sentence is a claim when a code span in it contains a letter. A sentence about behaviour that names no code in backticks is not a claim. A label inside a code span that holds more than labels (`rows[E1]`) is code, not a citation; a span of only labels (`[E1][E2]`) is one.

Understood labels: `[E3]`, `[E3][E5]`, `[E3, E5]` and `[E3-E5]` (all three), anywhere in the sentence. A label in backticks is still a label, and never makes a sentence a claim. A label on a sentence that is not a claim is checked and clickable but not counted. Labels in code blocks are ignored.

### The check (`app/citations/checker.py`)

`ChatService` runs `CitationChecker.check` once the answer is complete. Each label gets one status:

| Status | Meaning |
|---|---|
| `valid` | The excerpt was shown for this answer, and the file has the same lines in the same place now |
| `stale` | The excerpt was shown, but the lines no longer match, or the file cannot be read |
| `unknown` | No excerpt with that label was shown |

Each claim is then `cited`, or `unverified` with a reason:

| Reason | When |
|---|---|
| `missing` | No label in the sentence |
| `too_broad` | More than three different labels (about 36 lines at most). Wins over the others |
| `stale` | No valid label, at least one stale |
| `unknown` | Only unknown labels |

One valid label makes a claim cited; invalid ones beside it are still shown as such. The check compares the cited lines, not the whole file, and ignores line endings. It reads files through `RepositoryWorkspace`, so secret-like files stay unreadable. With no repository context there are no excerpts, so every claim is unverified. A check that fails (it never raises to the caller) leaves `citations` out, which means "not checked", not "uncited". `with_paths` writes each known label as `[path:start-end]` for the MCP tool.

**"Cited" does not mean true.** It says the lines exist, word for word. Whether they support the sentence is measured on a sample: see Round 4.

### What clients get

`POST /chat` returns `content` as the model wrote it, labels included, and `citations`:

```json
{
  "claims": [
    {"text": "`ChatService.chat` searches first [E7].", "status": "cited", "reason": null, "labels": ["E7"]}
  ],
  "excerpts": {
    "E7": {"path": "backend/app/chat/service.py", "start_line": 49, "end_line": 60, "status": "valid"}
  },
  "shown": [{"path": "backend/app/chat/service.py", "start_line": 40, "end_line": 120}]
}
```

Claims come in answer order, and each `text` is an exact piece of `content`, so a client finds it by searching forward (no character offsets). `excerpts` holds every label used outside code blocks; an unknown label has a status and no path. `shown` lists every range the model was given, nearby ranges merged. The MCP tool `answer_question` returns the same data with the labels in its text written as `[path:start-end]` ([MCP Server](mcp-server.md)).

### Stopping a repeating answer (`app/chat/repetition.py`)

Asking for citations made `qwen3:8b` repeat one sentence until the token limit in about 1 of 150 answers. `RepetitionGuard` reads an Ollama chat answer as it streams and stops it when the same sentence of 30 or more characters comes up a fourth time, then adds a note. Copies are counted only while nothing new is said: a sentence (long or short) or a line of fenced code that has not come up before starts the counting over; a short sentence is never counted, so a repeated "Done." cannot hide a loop, and a list whose items share a line is left alone. Replayed over 806 saved answers, it stops the 4 loops (1,554 to 2,905 words each) and no other answer. Edit planning does not use it, since code repeats lines.

---

## Key Files

### ChatService

- **File:** `app/chat/service.py`
- **Dependencies:** `RetrievalService`, `ContextAssembly`, `ChatProvider`, `CitationChecker` (required, so no answer goes out unchecked by accident)
- **Methods:**
  - `chat(request: ChatRequest) -> ChatResponse` — retrieve, assemble, generate, check; the response carries `citations`
  - `stream(request: ChatRequest) -> Iterator[ChatChunk]` — streaming variant; after the provider's chunks, one closing chunk with no text carries `citations`

### ContextAssembly (Interface)

- **File:** `app/context_assembly/providers.py`
- **Method:** `assemble(request: ContextAssemblyRequest) -> ContextAssemblyResponse`

### DefaultContextAssembly

- **File:** `app/context_assembly/service.py`
- Builds a `ChatPrompt` with system instruction + retrieved context (in labelled excerpts, plus a reminder) + user query, and returns the excerpts beside it

### ChatPrompt

- **File:** `app/chat/models.py`
- Contains a list of `ChatMessage` objects (role + content)

### ChatProvider (Interface)

- **File:** `app/chat/providers.py`
- **Methods:** `generate(prompt) -> ChatResponse`, `stream(prompt) -> Iterator[ChatChunk]`

### OllamaChatProvider

- **File:** `app/chat/ollama_provider.py`
- Default implementation communicating with local Ollama instance
- Chooses the context window for every request (see "Context window" below), and caps each answer at 4,096 tokens (`MAX_OUTPUT_TOKENS`, thinking included) or the room left in the window, whichever is smaller. Without the cap, a model caught in a repetition loop wrote one answer for over an hour and a half. An answer the cap cuts short ends with a note giving the real limit.
- With `stop_repeats` on (chat answers only), ends an answer that repeats a sentence, with a note.
- Streams under the hood, even for `generate()`, so the provider's `timeout_seconds` (default 120) means "Ollama sent nothing for that long", not "the answer took that long".

### CitationChecker

- **File:** `app/citations/checker.py` (with `claims.py`, `excerpts.py` and `models.py` in `app/citations/`)
- **Method:** `check(answer, excerpts, root_directory) -> AnswerCitations`
- Lives in its own module so a later sprint's review findings can use it too.

---

## Context window

RIP used to leave Ollama's context window (how many tokens the model can read and write in one go) to the machine's own setting. Measured on 2026-12-06 and 2026-12-07 on the reference laptop (RTX 4060, 8 GB) with `qwen3:8b`:

| Window | Where the model runs | Speed |
|---|---|---|
| 40,960 (what RIP got from the Ollama app's setting) | 46% on the CPU | about 9 tokens/s |
| 16,384 | 20% on the CPU | about 21 tokens/s |
| 8,192 | all on the GPU | about 40 tokens/s |

A window that is too small is worse than slow: Ollama drops the start of the prompt, instructions included, without an error. So `OllamaChatProvider` picks the window for each request: it estimates the prompt (its token count, cl100k, plus 10%, since Qwen counts differently), takes the smallest of 8,192, 16,384, 32,768, 65,536 and 131,072 that holds the prompt plus room for the answer (at least 2,048 tokens for chat, 4,096 for edit planning), and caps the answer at 4,096 tokens or the room left. Chat normally gets 8,192, which leaves about 3,000 tokens for the answer (estimated). Edit planning shares the provider and can send about 30,000 tokens, so it gets a larger one; moving between the two can make Ollama reload the model, a few seconds. Ollama never goes above the model's own maximum, so a larger edit prompt is still cut, as before. Hosted providers are unaffected. See [Models](models.md#context-window-ollama).

---

## Invariants

> [!IMPORTANT]

1. **Chat never indexes.** `ChatService` consumes retrieval results but never calls `IndexingService`.
2. **Chat never modifies files.** Repository modification belongs exclusively to the Editing subsystem.
3. **Prompt construction is owned by ContextAssembly**, not by ChatService.
4. **ChatProvider is an abstraction** — ChatService is not coupled to Ollama specifically.

---

## Extension Points

| Point | Mechanism | Example |
|-------|-----------|---------|
| Chat provider | Implement `ChatProvider` | Switch to a different LLM backend |
| Context assembly | Implement `ContextAssembly` | Custom prompt templates |
| Streaming | Uses `Iterator[ChatChunk]` | SSE events to frontend |

> [!TIP] To add a new LLM backend: implement `ChatProvider` and register it in `providers.py`. No chat service or context assembly changes are needed.

---

## Why This Design

Chat is intentionally decoupled from indexing. Project initialization indexes the project, and the route's freshness step (not `ChatService`) updates files changed since; `ChatService` itself never triggers indexing. This prevents accidental performance issues and keeps the architectural boundary clear.

Context assembly is a separate abstraction because prompt construction strategy may evolve independently of chat orchestration.

---

## Known Limitations

- No conversation history management beyond a single request-response cycle
- Context assembly uses a fixed prompt template — no customization exposed. It was chosen by measurement; see Measuring Answer Quality.
- A cited claim is not a true claim. Only sentences that name code in backticks are claims, so a sentence about behaviour that names none is neither counted nor marked.
- A model sometimes leaves a claim without a label. On the held-out questions about one claim in four was not cited (see Round 4).

---

## Measuring Answer Quality

`python -m eval.answers` asks the search questions (`backend/eval/benchmarks.py`, and the held-out `backend/eval/holdout.py` with `--set holdout`) through the same chat service the app uses, with the configured chat model, and scores every answer:

- **Coverage:** the share of the question's expected files the answer cites, symbols it names and concepts it explains, averaged.
- **Invented names:** file paths, and names in code spans, that exist nowhere in the repository. Runtime files the code mentions (such as `.rip/project.json`) count as real. The scorer's own files count only for their paths and the names they define, since their examples are made up on purpose.
- **Refusals**, length and time per answer.
- **Claims** (since Sprint 18): claims per answer, the share that are cited and the unverified ones by reason, and seconds per answer. Coverage is scored on the text with its citation labels removed, so a label such as `E12` is never mistaken for an invented name and the number stays comparable with runs from before citations. An answer that cites `[E7]` instead of writing the path scores lower, although the reader sees the file; "coverage counting cited files" is reported beside the strict number.

`python -m eval.citations` measures the other half: whether cited code supports its sentence (see Round 4). The held-out set is now 40 questions (it was 15). Every run also reports the original 15 on their own. Retrieval and coverage numbers from before Sprint 18 compare only with those 15.

```powershell
cd backend
..\.venv\Scripts\python.exe -m eval.answers --root <path of an indexed copy of this repository> --json answers.json
```

Each run is also saved to `.eval-runs/` as `answers-<UTC time>.json` unless `--json` names another file. Settings → Accuracy shows the latest run of each kind.

Keyword coverage only stands in for a useful explanation, so read the answers in the JSON report too. The model answers differently every run: run each version at least twice, and count a change only if it beats the gap between two runs of the same version. Keep the JSON report outside the repository, or the next run will treat its invented names as real.

Index the copy right before measuring, and do not edit it during the runs. An index older than the code makes the model refuse, correctly, questions about code it was never shown, which looks like an over-cautious prompt: every held-out refusal in round 1 below came from an index one day older than the code.

**Round 1: prompt changes (2026-11-26, Sprint 14; `qwen3:8b`, thinking off).** These ran against an index built on 2026-11-25, older than some of the code the questions ask about. Every version used the same index, so the comparisons between versions hold; the absolute numbers do not (see round 2). The baseline answered tersely and cited few files. Each version was run twice on the 34 tuning questions:

| Version | Coverage | Answers inventing a name | Refusals | Words | Kept? |
|---|---|---|---|---|---|
| Baseline: rules-only instruction, 2,000-token context | 33.7% / 35.9% | 6% / 3% | 3% / 6% | ~150 | |
| Context raised to 4,000 tokens | 37.2% / 39.3% | 3% / 6% | 3% / 3% | ~150 | yes, with the next row |
| Instruction asks to explain the flow ("explain") | 44.7% / 42.7% | 3% / 6% | 0% / 0% | ~115 | |
| Both ("explain4k") | **46.1% / 46.5%** | 6% / 3% | 0% / 0% | ~114 | **in use** |
| Both, plus "cover every part, step by step" ("thorough4k") | 51.3% / 47.2% | 12% / 6% | 3% / 3% | ~190 | no: invented more, including vector stores RIP does not have |

The 4,000-token context only changes the prompt for the 6 questions whose retrieved code exceeds 2,000 tokens. On those 6, coverage rose from 34% to 47%; on the other 28 it moved within run-to-run noise. "explain" made 19 questions better and 7 worse, and left 8 unchanged. No answer reached the 4,096-token output cap.

Confirmed on the 15 held-out questions, never used for tuning:

| Version | Coverage | Answers inventing a name | Refusals |
|---|---|---|---|
| Baseline | 33.9% / 28.9% | 13% / 0% | 27% / 27% |
| explain4k | **42.2% / 43.9%** | **0% / 0%** | 27% / 27% |

explain4k grounds answers better rather than explaining more: file citations doubled (about 24% to 48% on the tuning set), but answers got shorter and concept coverage stayed level. "thorough4k" explained more but invented more. Its inventions were of three kinds: shortened real names (`Indexer` for `RepositoryIndexer`), "for example" implementations the code does not have (Pinecone, Weaviate), and real paths written as dotted modules (`app.indexing.service.py`).

**Round 2: a fresh index, and deeper answers (2026-11-27).** Measured against a copy of `main` at `72c8f06` indexed just before the runs (344 files, 1,337 chunks), so editing the code during the runs could not change what was measured. Two variants added one rule aimed at all three kinds of invention ("copy paths and names exactly as they appear in the context; give no examples the context does not show"): "exact4k" added it to explain4k, "thoroughexact4k" to thorough4k.

| Version (tuning, 34) | Coverage | Answers inventing a name | Refusals | Words | Seconds |
|---|---|---|---|---|---|
| explain4k (in use) | 52.3% / 50.3% | 3% / 6% | 0% / 0% | ~135 | 26 |
| exact4k | 53.0% / 50.5% | 3% / 3% | 0% / 0% | ~132 | 25 |
| thoroughexact4k | 54.3% / 55.3% | 6% / 3% | 0% / 0% | ~203 | 37 |

| Version (held out, 15) | Coverage | Answers inventing a name | Refusals | Words |
|---|---|---|---|---|
| explain4k (in use) | **66.7% / 61.7%** | 7% / 0% | 0% / 0% | ~148 |
| thoroughexact4k | 53.3% / 55.0% | 0% / 0% | 0% / 0% | ~227 |

- **The fresh index did more than any prompt.** With no prompt change, explain4k went from 46% to 51% on the tuning questions and from 43% to 64% held out, and held-out refusals fell from 27% to 0%. Three of the four questions refused in round 1 asked about code newer than the old index (the API token, the sign-in link, Ollama's `think` setting). The fourth expects `SignIn.tsx`, which search still misses; the model now answers from what search does find.
- **exact4k made no measurable difference** and is not used.
- **thoroughexact4k was rejected.** It was better on the tuning questions (16 better, 7 worse, 11 unchanged; about 50% longer answers) but worse held out (2 better, 6 worse, 7 unchanged). Its held-out answers name classes instead of files (`ChangeApplier` rather than `change_applier.py`), so file citations fell from 57-63% to 33-40%, while concept coverage rose only slightly (67-70% to 70-73%). A tuning gain that reverses on held-out questions is what the held-out set exists to catch.

What is left: deeper answers are still open. Two rounds of prompt wording have not produced them without a cost elsewhere, while a stale index cost more coverage than any wording gained.

**Round 3 (Sprint 15): a stale index with and without freshness (2026-11-28).** The same frozen snapshot of `main` at `72c8f06` and the same 15 held-out questions, answered with the app's own instruction and the 4,000-token context (explain4k's setting). The index was made stale for exactly the six files the four round-1 refusals need (`authStore.ts`, `SignIn.tsx`, `ollama_provider.py`, `llm/config.py`, `main.py`, `api_token.py`): they were indexed as of `7fb2b68` (2026-11-25), then the `72c8f06` versions were written back, leaving 7 files out of date (the six, plus the empty `.pre-commit-config.yaml`: at measurement time an empty file counted as changed on every check, a defect found during this measurement and fixed in commit 2c74c0e). The index was re-staled before every run. "Freshness off" calls `ChatService` directly, as the eval always did; "freshness on" first calls `IndexFreshness.refresh` before each question, as the routes do.

| Held out, 15 questions | Coverage | Files cited | Answers inventing a name | Refusals |
|---|---|---|---|---|
| Fresh index (round 2, explain4k) | 66.7% / 61.7% | 63% / 57% | 7% / 0% | 0% / 0% |
| Stale index, freshness off | 53.9% / 56.7% | 37% / 37% | 7% / 0% | 0% / 0% |
| Stale index, freshness on | 65.6% / 65.0% | 60% / 53% | 0% / 0% | 0% / 0% |

With freshness on, the first question of each run updated the 7 changed files in 7.5 s and 8.1 s; every later check took 0.2 to 0.7 s.

Conclusion: without freshness, a stale index cost 10 to 13 points of coverage (mostly files cited, 63% to 37%); with it, coverage matched the fresh index within the 5-point gap between the two fresh runs. The expected refusals did not return: this time the model answered from what search found instead of refusing, so the stale index showed up as answers that cite fewer of the right files, not as refusals. Run times in this round (41 to 114 s per answer) are not comparable with round 2's (about 27 s): the laptop was slower.

**Round 4 (Sprint 18): line-level citations (2026-12-08 and 2026-12-09).** The question: how much of an answer is cited, and does asking for citations cost anything else? Every version ran twice, thinking off, on the same frozen and freshly indexed copy of the repository (a snapshot of v1.4.0), with the 8,192-token window, which is also what the baseline used. The baseline is the instruction and context as they were before Sprint 18, so citations are the only difference. In the tables, "a / b" is the first and the second run. Two things changed before the runs: the held-out set grew from 15 to 40 questions (25 new ones, written and committed before any prompt work, in areas the tuning set does not cover), and the scorer drops citation labels before scoring.

Eight instruction wordings were tried on the 34 tuning questions, not three: wordings 1 to 6 made answers shorter (3.4 to 4.3 claims per answer, strict tuning coverage 38% to 49%), which would have made the cited share look better by claiming less. Wording 7 ships: the instruction that asks for a label on every sentence naming code, plus a reminder after the code, where a small model follows it best. Wording 8, the runner-up, also ran held-out. The choice was made on the tuning set.

`qwen3:8b`, 8,192-token window, all of it on the GPU:

| | Baseline, tuning (34) | Wording 7, tuning (34) | Baseline, held-out (40) | Wording 7, held-out (40) |
|---|---|---|---|---|
| Coverage, strict (labels removed) | 47% / 49% | 48% / 50% | 58% / 54% | **49% / 53%** |
| Coverage, counting cited files | same | 54% / 56% | same | 62% / 65% |
| File coverage, strict | 44% / 45% | 42% / 41% | 51% / 46% | 40% / 42% |
| Concept coverage | 51% / 55% | 57% / 59% | 64% / 61% | 59% / 64% |
| Original 15 held-out questions, strict | – | – | 57% / 54% | 51% / 56% |
| Claims per answer, median | 5 / 5 | 5 / 5 | 4 / 5 | 5 / 4.5 |
| Claims cited | – | 85% / 81% | – | 69% / 76% (84% / 76% without one runaway answer) |
| Answers with under half their claims cited | – | 2 / 1 of 34 | – | 1 / 5 of 40 |
| Answers inventing a name | 0% / 0% | 6% / 0% | 5% / 5% | 2% / 8% (1 and 3 of 40) |
| Refusals | 0 | 0 | 0 | 0 |
| Runaway answers (repeating until the token limit) | 0 | 0 | 0 | 1 / 0 (measured before the repetition guard) |
| Seconds per answer | about 7 to 8 | 8.3 / 8.3 | about 7 to 8 | 10.4 / 8.6 |

Wording 8 on held-out: strict coverage 51% / 50%, with cited files 65% / 62%, claims cited 77% / 78%.

`qwen3:14b`, same snapshot, same questions, same two runs each. The baseline is the last commit before the citation code (8477774):

| | Baseline, held-out (40) | Wording 7, held-out (40) |
|---|---|---|
| Coverage, strict (labels removed) | PENDING-14B | PENDING-14B |
| Coverage, counting cited files | PENDING-14B | PENDING-14B |
| Claims per answer, median | PENDING-14B | PENDING-14B |
| Claims cited | PENDING-14B | PENDING-14B |
| Answers with under half their claims cited | PENDING-14B | PENDING-14B |
| Answers inventing a name | PENDING-14B | PENDING-14B |
| Refusals | PENDING-14B | PENDING-14B |
| Seconds per answer | PENDING-14B | PENDING-14B |

**The strict coverage criterion is missed.** Averaged over the two runs, held-out coverage with `qwen3:8b` fell from 56% to 51%. Two runs of the same version differ by 4 points, so this is a real drop, though a small one. All of it is files: the model now cites a file by label instead of writing its path in the text, and the strict number does not count that (counting cited files the same answers score 62% / 65%, above the baseline). Concept coverage is level (64% / 61% to 59% / 64%), claims per answer are level, and invented names and refusals did not rise beyond noise. The wording stays on the branch, and the owner decides with the pull request: keep it, change the wording, or accept the cost.

**Support, sampled.** "Cited" says the lines exist; it does not say they support the sentence. 50 cited claims per model were drawn at random from the final version's held-out answers (at most 3 per answer first, so one runaway answer cannot fill the sample; fixed seed), each with all its valid cited code. **Claude labelled all 100** from the sentence and the cited code alone, as *supports* or *does not support*; a sentence only partly supported counts as not supported. **The owner then labelled 30 of them (15 per model) without seeing Claude's label.** The numbers below are therefore Claude's judgement, with the owner's disagreement beside them as the measure of how far to trust it. If the owner had disagreed on more than 6 of the 30, the share would not be published.

| Model | Cited claims that the code does not support (Claude, of 50) | The owner disagreed with Claude (of 15) |
|---|---|---|
| `qwen3:8b` | PENDING-SUPPORT | PENDING-SUPPORT |
| `qwen3:14b` | PENDING-SUPPORT | PENDING-SUPPORT |

**What the numbers miss.** From reading 9 answers by hand: some sentences about behaviour name no code in backticks, so they are not claims and are never checked; a few sentences are wrong although they are cited; and short questions still get two or three paragraphs. Other limits of the measurement: thinking was on in one baseline tuning run only (coverage 59%, but 18% of answers invented a name and each took about 18 s); the 8,192-token window leaves about 3,000 tokens for an answer, and with thinking on none of 34 tuning answers was cut off; and the repetition guard (Sprint 18) was added after the held-out runs, so the one runaway answer in them is real and the guard is tested by replaying 806 saved answers, not by a new run.

---

## Related Documents

| Document | Link |
|----------|------|
| Retrieval | [retrieval.md](retrieval.md) |
| Editing | [editing.md](editing.md) |
| Storage | [storage.md](storage.md) |
| System Overview | [../system-overview.md](../system-overview.md) |
| ADR-0012 | [../../adr/adr-0012-repository-aware-chat.md](../../adr/adr-0012-repository-aware-chat.md) |
| ADR-0017 | [../../adr/adr-0017-prompt-construction.md](../../adr/adr-0017-prompt-construction.md) |
| ADR-0024 | [../../adr/adr-0024-line-citations.md](../../adr/adr-0024-line-citations.md) |
