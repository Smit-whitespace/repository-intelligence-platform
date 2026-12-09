# ADR-0024: Line-Level Citations

**Status:** Adopted

**Context:**

RIP's promise is that a developer can check any claim in one click. Until Sprint 17 an answer named files and functions, and the reader had to go and find them. The model was never shown a line number, and nothing checked what it said it had read.

Constraints from earlier decisions: retrieval and chat never index (ADR-0004, ADR-0012); repository files are read only through `RepositoryWorkspace`, which refuses secret-like files; RIP never switches model or provider on its own (ADR-0018); and the models are small local ones (`qwen3:8b` and `qwen3:14b`, measured on an RTX 4060 with 8 GB of video memory), which count lines badly and follow long instructions loosely.

**Decision:**

- **Show the model code in labelled excerpts.** Each chunk that fits the 4,000-token code budget is cut into excerpts of at most 12 lines. A cut falls on a blank line or just before a definition (`def`, `async def`, `class`, `function`, `const`, a decorator, `export`, a heading) when that leaves a piece of at least 4 lines, and otherwise after 12 lines. Each excerpt starts with a label that is only `[E7]`. RIP keeps the path and line range itself. Putting `path:40-51` in every label cost 915 tokens per 4,000 tokens of code instead of 168 (Python: 1,154 instead of 224). Labels are added after the budget is spent, so the model sees the same code as before. An excerpt's recorded range leaves out blank lines at its ends. The context overview lists only files whose code is included.
- **Ask for a label on every sentence that names code.** The instruction asks the model to end such a sentence with the label of the excerpt it comes from, and repeats the request after the code, where a small model follows it best. Eight wordings were tried on the tuning questions. Wording 8 ships: its reminder asks for "the direct answer, then a full explanation that names every relevant file by path and every class and function involved", then for the labels. Wording 7 asked for "two or three full paragraphs", which cut `qwen3:14b`'s claims per answer by about 40% (see Consequences).
- **A claim is a sentence with a code span in it.** A sentence is a claim when a backtick span in it contains a letter. Code blocks and headings are not claims, and neither are sentences that name no code in backticks. Labels `[E3]`, `[E3][E5]`, `[E3, E5]` and `[E3-E5]` are understood anywhere in the sentence.
- **Check each label once the answer is complete.** `CitationChecker` (`app/citations/checker.py`) gives a label one status: `valid` (the excerpt was shown for this answer, and the file has the same lines in the same place now), `stale` (it was shown, but those lines changed or the file cannot be read) or `unknown` (no such excerpt was shown). A claim is `cited` when at least one of its labels is `valid`, and otherwise `unverified` with a reason: `missing`, `too_broad`, `stale` or `unknown`. A claim with more than three different labels is `too_broad` whatever else is true, so a long list of excerpts cannot pass by being broad: three labels is at most about 36 lines.
- **Compare the cited lines, not the whole file.** An edit elsewhere in the file that does not move the cited lines leaves the citation valid. Line endings are ignored. The file is read through `RepositoryWorkspace`.
- **Say it in the data.** `ChatResponse.citations` holds `claims`, `excerpts` (by label, with path, lines and status) and `shown` (every range the model was given). The stream sends one `citations` event after the last text. MCP gets a read-only tool, `answer_question`, whose text writes each label as `[path:start-end]`. `content` always keeps the answer as the model wrote it.
- **The word is "cited", never "verified".** The app, the API and the docs say a claim is cited, or unverified.
- **Choose the context window.** `OllamaChatProvider` no longer leaves it to the machine's Ollama setting. It estimates the prompt (token count plus 10%), picks the smallest of 8,192, 16,384, 32,768, 65,536 and 131,072 that leaves room for the answer (at least 2,048 tokens for chat, 4,096 for edit planning), and caps the answer at 4,096 tokens or the room left, whichever is smaller. The reason is in Consequences.
- **Stop an answer that repeats itself.** Asking for citations made `qwen3:8b` repeat one sentence until the token limit in about 1 of 200 answers. `RepetitionGuard` (`app/chat/repetition.py`) stops an Ollama chat answer when the same sentence of 30 or more characters comes up a fourth time, and says so in a note. Copies are counted only while nothing new is said: a sentence (long or short) or a line of fenced code that has not come up before starts the counting over; a short sentence is never counted, so a repeated "Done." cannot hide a loop, and a list whose items share a line is left alone. It is not used for edit planning, whose output is code.
- **When most claims are unverified, list what the model was shown.** The owner decided this on 2026-12-08: when fewer than half of an answer's claims are cited, the chat page also lists the files and line ranges the model was given.

**What the check proves, and what it does not:**

A cited claim means the model was shown those lines for this answer and the file still contains them, word for word. It does not mean the sentence is true or that the lines support it. A model can cite the right lines for a wrong sentence, or any lines for a sentence about something else.

Support is measured separately, on a labelled sample (`python -m eval.citations`): 50 cited claims per model are drawn at random from the held-out answers, each with its cited code. Claude labels them *supports* or *does not support* from the sentence and the code alone. The owner labels 30 of them (15 per model) without seeing Claude's label. The published share is a share Claude labelled, with the owner's disagreement beside it, and not a measurement by RIP. If the owner disagreed on more than 6 of the 30, the share would not be published. Results: [Round 4](../architecture/backend/chat.md#measuring-answer-quality).

**Consequences:**

Positive:
- Every sentence that names code ends in a link to a few lines, or is marked unverified. One click opens the code panel with the lines highlighted.
- REST clients, the stream and MCP agents get the same result as data.
- A stale index, an edited file or a made-up label is shown as such. A label the model never saw is not a button.
- With a window the prompt fits, chat on `qwen3:8b` runs fully on the GPU: about 40 tokens/s at 8,192, against about 9 tokens/s at the 40,960 window RIP got before from the Ollama app's setting (46% of the model on the CPU), and about 21 tokens/s at 16,384 (20% on the CPU). A window that is too small is worse than a slow one: Ollama drops the start of the prompt, instructions included, without an error, so on a machine left at Ollama's 4k default the old prompt and answer did not fit.

Negative:
- **The strict coverage criterion was missed.** On the 40 held-out questions, with labels removed from the text, coverage fell from 58% / 54% to 51% / 50% with `qwen3:8b` (mean 56% to 50.5%) and from 64% / 64% to 52% / 56% with `qwen3:14b` (mean 64% to 54%); the gap between two runs of the same version is up to 5 points. Nearly all of the loss is files that are now cited by label instead of named in the text: counting cited files, coverage is 65% / 62% and 65% / 67%, at or above the baseline. The reader sees those files, but the strict number is the one the exit criterion named. The owner decides with the pull request. Wording 7 scored 49% / 53% and 52% / 49% strict, with a median of 4 claims per answer on 14B against 6.5 / 7 before.
- **About three claims in four are cited on held-out questions** (77% and 78% with `qwen3:8b`, 73% in both runs with `qwen3:14b`), and 2 to 4 of 40 answers in a run had fewer than half their claims cited. There is no target for this share; the first measurement sets what can honestly be promised.
- **Only sentences that name code in backticks are claims.** A sentence about behaviour that names none is not counted and not marked. A few cited sentences were also wrong when read by hand.
- **The answer room is smaller.** At 8,192 a chat answer has about 3,000 tokens (estimated), down from 4,096. Thinking uses the same room; with thinking on, 34 tuning answers were none cut off. Moving between chat and edit planning (which can send about 30,000 tokens, and so gets a larger window) can make Ollama reload the model, a few seconds.
- **Ollama never goes above the model's own maximum window,** so an edit prompt larger than that is still cut, as before.
- **The held-out set grew from 15 to 40 questions,** so one question now moves the result by 2.5 points instead of about 7. Earlier retrieval and coverage numbers compare only with the original 15, which every held-out run now reports separately.
- **The rendered checks need Chrome** and one development-only dependency, Playwright (the owner approved it on 2026-12-08). They run in CI for the first time with this sprint's pull request.

**Alternatives Considered:**

- **A label with the path and line range in it (`[E3:4-6]`).** Small models miscount lines, and a wrong range still passes the check. Rejected; RIP owns the ranges.
- **RIP adds citations itself, by looking up the names in the code it showed.** That shows where a name appears, not what the model based its sentence on. Rejected.
- **One citation per whole chunk.** A chunk is up to hundreds of lines, so nearly any claim would pass. Rejected as the anti-goal "citations that pass by being broad".
- **A model that judges whether the lines support the sentence, inside RIP.** A second small model's opinion presented as a check. Rejected; support is sampled and published instead.
- **Compare the whole file** (the direction document's first idea). Any edit anywhere would make every citation stale. Comparing the cited lines is more exact.
- **Leave the context window to Ollama.** Measured worse in speed and, on a small default, in correctness (above). Rejected.
- **Reference screenshots for the rendered checks.** Fonts differ between Windows and the CI machine. The checks read drawn pixels and compare contrast instead.
