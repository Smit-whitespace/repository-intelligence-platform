# Sprint 18 — Line-Level Citations: Design

> **Status:** Approved by the owner (2026-12-08)
> **Plan:** [Line-Level Citations Implementation Plan](../plans/2026-12-08-line-citations.md)
> **Sprint:** 18 (the direction document, written before the renumbering, calls it Sprint 17)
> **Direction:** [RIP Direction](2026-11-28-rip-direction-design.md)

## Intent

RIP's promise is that a developer can check any claim in one click. Today an answer names files and functions, and the developer has to go and find them. The model never sees a line number, and nothing checks what it says it read.

After this sprint, every sentence that names code ends in a link to the few lines it came from. RIP checks that the model was really shown those lines and that the file still contains them. A sentence without such a link stays visible and is marked unverified.

RIP does not check whether the lines *support* the sentence. That is measured on a labelled sample and published.

The sprint also fixes how the code panel shows its states, after a reader's comment on the Sprint 17 post: a citation is no use if the lines it opens don't stand out.

## Goals

- Every sentence that names code has a checked citation or is marked unverified.
- One click on a citation opens the code panel with the cited lines highlighted.
- The same results reach REST clients, the stream and MCP agents as data.
- The prompt fits Ollama's context window by design, not by luck.
- Both citation numbers are measured on `qwen3:8b` and `qwen3:14b`.
- The selection, the cited lines and changed diff lines stand apart from plain code in all four themes, checked in a real browser.

## Non-goals

- A model that judges citations inside RIP.
- Deeper answers, better search, or a different default model.
- Checking code blocks in answers. Only sentences are claims.
- Re-chunking or re-indexing projects.
- Cited review findings (Sprint 19). The checker is a module of its own so Sprint 19 can use it.

## Anti-goals

- Citations that pass by being broad: a whole chunk, or a long list of excerpts.
- A better share because answers make fewer claims.
- A link to lines that changed after indexing, shown as if they were current.
- The word "verified" on a cited sentence. RIP checks the link, not the meaning.

## Constraints

- ADR-0004 and ADR-0012 stand: retrieval and `ChatService` never index.
- Secret-like files stay unreadable. The checker reads files through `RepositoryWorkspace`, with its path rules.
- No silent provider or model switch.
- One new dependency: Playwright, development only. The owner approved adding it on 2026-12-08; the install itself is confirmed when it happens.
- The `qwen3:14b` download (about 9.3 GB) needs the owner's OK when measuring reaches it.
- Measured on an RTX 4060 with 8 GB of video memory. A ~30B model does not fit.

## Approaches

| | How it works | Trade-off | Decision |
|---|---|---|---|
| 1 | **Small excerpts, cited by label.** Code is shown in pieces of at most 12 lines, each with a label. The model ends a sentence with `[E7]`. | Costs some context for labels. The range is narrow by construction | **Chosen by the owner** |
| 2 | One label per chunk plus line offsets (`[E3:4-6]`) | Small models miscount lines, and a wrong range still passes the check | Rejected |
| 3 | RIP attaches citations itself by looking up names in the code it showed | Shows where a name appears, not what the model based its sentence on | Rejected |

## What the owner decided

- A claim is **each sentence that names code** (a path or name in backticks). It needs a citation or it is marked unverified. Linking sentences that name no code are not claims.
- Approach 1.
- **Claude labels the support sample, and the owner spot-checks 30 pairs.** The release says so.
- Playwright may be added for the rendered checks.

Everything below that is not in this list or in the direction document is the author's call, open to correction.

## Excerpts

`DefaultContextAssembly` chooses the same code as today. It then splits each included chunk into excerpts and labels them `E1`, `E2`, … in the order shown:

```
File: backend/app/chat/service.py

[E7]
    def chat(
        self,
        request: ChatRequest,
...
[E8]
        search_response = (
```

- **At most 12 lines.** A cut prefers a blank line or the start of a definition, and otherwise falls at 12 lines. An excerpt's line range leaves out blank lines at its ends.
- **The label is only `[E7]`.** RIP keeps the path and line range itself. Measured on this repository, per 4,000 tokens of code:

  | Label | 12-line excerpts, all files | Python only |
  |---|---|---|
  | `[E7]` | 168 tokens | 224 tokens |
  | `[E7] path:40-51` | 915 tokens | 1,154 tokens |

- **Labels don't use up the 4,000-token code budget,** so the model sees the same code as before and the comparison with the baseline is fair.
- **The context overview lists only files whose code is included.** Today it also lists files the budget cut.
- `ContextAssemblyResponse` also returns the excerpts: label, path, first and last line, text.

Excerpts are cut when the answer is prepared, so existing indexes keep working.

## Instruction

The current instruction was chosen by measurement and stays. One rule is added: end every sentence that names a file or code with the label of the excerpt it comes from, such as `[E3]`.

At most three wordings are tried, on the tuning questions only. If all three lower held-out coverage beyond noise, work stops and the owner decides.

**What happened (2026-12-09):** eight wordings were tried, because the first six made answers shorter. The chosen one also repeats the request after the code, where a small model follows it best. On the held-out questions it scores 49% and 53% on the strict number, against 58% and 54% before: about a point more than noise, so it misses the exit criterion below. Concepts are level. The loss is files that are now cited instead of named in the text; counting cited files, it scores 62% and 65%. The wording is on the branch, and the owner decides with the pull request.

Asking for citations also made `qwen3:8b` repeat one sentence until the token limit in about 1 of 150 answers. RIP now stops an answer when the same sentence comes up a fourth time.

## Claims

RIP splits the finished answer, with line breaks normalised to `\n`, like this:

- Fenced code blocks and headings are skipped. A line that is entirely bold counts as a heading.
- Every other line, including a list item, is at least one sentence. A line is split after `.`, `!` or `?` when a space and a new sentence follow. It is never split inside backticks or after abbreviations such as "e.g.".
- Labels right after the full stop belong to the sentence before them.
- A sentence is a claim when a code span in it contains a letter. Lead-ins such as "`ChatService` does three things:" count: the rule is the owner's, with no exceptions for convenience.

**Labels understood:** `[E3]`, `[E3][E5]`, `[E3, E5]` and `[E3-E5]` (which means all three). A label anywhere in the sentence counts, not only at its end. A label the model wraps in backticks is still a label, and never makes a sentence a claim.

**Labels on sentences that aren't claims** are checked and clickable too. They just don't count in the totals. Labels inside fenced code blocks are ignored.

## The check

Each citation gets one status:

| Status | Meaning |
|---|---|
| `valid` | The excerpt was shown for this answer, and the file has the same lines in the same place now |
| `stale` | The excerpt was shown, but those lines no longer match the file, or the file can't be read |
| `unknown` | No excerpt with that label was shown |

Each claim is then `cited` or `unverified`, with a reason when unverified:

| Reason | When |
|---|---|
| `missing` | No label in the sentence |
| `too_broad` | More than three different labels, so more than about 36 lines |
| `stale` | No valid citation, at least one stale |
| `unknown` | Only unknown labels |

`too_broad` wins over the other reasons. Otherwise one valid citation makes the claim `cited`; any invalid ones beside it are still shown as such.

The check compares the cited **lines**, not the whole file. The direction document asked for the whole file; comparing lines is more exact, because an edit elsewhere in the file that doesn't move the cited lines leaves the citation valid. Line endings are ignored.

With no repository context there are no excerpts, so every claim in the answer is unverified.

The excerpt splitter, the claim splitter and the checker live in a new `app/citations` module. `ChatService` runs the check after the answer is complete.

## What clients get

**REST:** `content` keeps the answer as the model wrote it, labels included. `ChatResponse` gains `citations`:

```json
{
  "claims": [
    {
      "text": "`ChatService.chat` searches first [E7].",
      "status": "cited",
      "reason": null,
      "labels": ["E7"]
    }
  ],
  "excerpts": {
    "E7": {
      "path": "backend/app/chat/service.py",
      "start_line": 49,
      "end_line": 60,
      "status": "valid"
    }
  }
}
```

- Claims come in answer order. Each `text` is an exact piece of `content`, its labels included, so a client finds them by searching forward. No character offsets, which Python and JavaScript count differently.
- `excerpts` holds every label used outside code blocks. An unknown label has a status and no path.

**Stream:** text events as today, then one `citations` event with the same JSON, then the end.

**MCP:** a new read-only tool, `answer_question(question)`. It updates changed files first, like `search_semantic`, then answers with the configured chat model.
- In its text, each valid or stale label is replaced by `[path:start-end]`, so it reads on its own. The claims come with it as data, and so does the index note.
- It takes the chat service from a function, not an instance, so a model configuration change still applies without a restart.
- Chat provider and model configuration errors are reported as tool errors.
- Its description says it can take a minute or more.

## In the app

```
Chat updates changed files first, then searches the index.
`ChatService.chat` runs the search.  [service.py:49]
It passes the results to `DefaultContextAssembly`.  [service.py:62] [service.py:96]
`RetrievalService` caches every query.  ⚠ unverified

2 of 3 claims cite code
```

- **A citation is a small button** showing the file name and first line. Its tooltip and accessible name give the full path and range.
- **Clicking it** opens the code panel, scrolls to the first line and highlights the whole range. The code panel's target gains an optional end line; "Open in editor" goes to the first line.
- **A stale citation** still opens the file. It is marked "changed", and its tooltip says the lines no longer match the file.
- **An unknown label** is not a button. The sentence is marked unverified unless another citation is valid.
- **"unverified" is a word with an icon,** not only a colour. Its tooltip gives the reason in plain words.
- **While the answer streams,** labels show as muted text. They become buttons when the `citations` event arrives.
- **If the answer is stopped or fails,** the labels stay muted and a line says the citations were not checked.
- **Copying an answer** replaces labels with `(path:start-end)`.
- **An answer with no claims** shows no summary line.

**When most claims are unverified** (decided by the owner on 2026-12-08): when fewer than half of an answer's claims are cited, the answer also lists the files and line ranges the model was shown. On the held-out questions that is 1 to 5 of 40 answers.

## Context window

RIP never tells Ollama how large a context window to use, so the machine's own setting decides. Measured on 2026-12-06 and 2026-12-07 on the reference laptop with `qwen3:8b`:

| Window | Where the model runs | Speed |
|---|---|---|
| RIP today (40,960, from the Ollama app's setting) | 46% on the CPU | about 9 tokens/s |
| 16,384 | 20% on the CPU | about 21 tokens/s |
| 8,192 | all on the GPU | about 40 tokens/s |

A window that is too small is worse than slow: Ollama drops the start of the prompt, instructions included, without an error. On a machine left at Ollama's 4k default, RIP's chat prompt plus its answer does not fit.

So `OllamaChatProvider` chooses the window for each request:

- **Estimate the prompt:** its token count (cl100k) plus 10%, since Qwen counts differently.
- **Pick the smallest window** from 8,192, 16,384, 32,768, 65,536 and 131,072 that holds the prompt plus room for the answer: at least 2,048 tokens for chat and 4,096 for edit planning.
- **Cap the answer** at 4,096 tokens or the room left in the window, whichever is smaller. The "cut off" note states the real limit.

Chat then normally gets 8,192. Edit planning shares this provider and can send about 30,000 tokens, so it gets a larger window when it needs one. Moving between the two can make Ollama reload the model, which takes a few seconds.

At 8,192 a chat answer has about 3,000 tokens of room (estimated), down from 4,096. That is plenty with thinking off, where answers run about 150 words. Thinking uses the same room, so step 1 of the work also runs the tuning questions with thinking on. If any answer is cut off, chat reserves the full 4,096 instead and gets a 16,384 window.

**Known limit:** Ollama never goes above the model's own maximum, so an edit prompt larger than that is still cut, as it is today.

Hosted providers are unaffected.

## Measuring

**Questions.** The held-out set grows from 15 to 40, so one question moves the result by 2.5 points instead of about 7. The 25 new questions are written and committed before any prompt work, in areas the tuning set doesn't cover, and the owner can read them first. The original 15 are also reported separately.

**Baseline.** The current instruction and context, with the new context window. That leaves citations as the difference being measured.

**Runs.** Every version runs twice on the same frozen, freshly indexed copy of the repository, with thinking off as in earlier rounds. Noise is the gap between two runs of the same version.

**`python -m eval.answers` also reports,** for the baseline too where it applies:
- the share of claims that are cited, and the unverified ones by reason;
- claims per answer, and the share of sentences that are claims, to catch answers that claim less;
- seconds per answer.

**Coverage is scored on the text with its labels removed,** so it is on the same footing as the baseline, and `E12` is not mistaken for an invented name. An answer that cites `[E7]` instead of writing the path then scores lower, although the reader sees the file. Coverage that also counts cited files is reported beside it. The exit criterion uses the stricter number.

**Support sample.** A new `python -m eval.citations` command:
1. `sample` draws 50 cited claims per model at random from the final version's held-out answers, with a fixed seed, each with all its valid cited code.
2. Claude labels all 100 in a development session, from the sentence and the cited code only: *supports* or *does not support*. A sentence that is only partly supported counts as *does not support*. Claude's labels go in their own file.
3. `label` shows the owner 30 of them (15 per model, random) one at a time, **without Claude's answer**. It saves after each one, so it can be done in short sittings.
4. `report` gives the share that does not support its claim per model, and how often the owner disagreed with Claude.

The release states the share, that Claude labelled it, and the disagreement. If the owner disagrees on more than 6 of the 30, the share is not published and the owner decides what to do.

Settings → Accuracy shows the share of claims cited, claims per answer and the support result, from the latest run of each kind as today. The numbers for both models go in the docs and the release notes.

## Code panel states

**Selection.** Today it is too faint to see in some themes. It becomes the accent colour with the accent's own text colour, in the code panel and everywhere else. The separate `selection` colour token goes away. Contrast, calculated from the theme colours:

| | Workbench dark | Workbench light | Paper | Instrument |
|---|---|---|---|---|
| Selection against code, today | 2.00 | 1.29 | 1.06 | 2.49 |
| Selection against code, new | 6.49 | 5.22 | 7.01 | 8.91 |
| … against the cited lines | 5.33 | 5.88 | 8.43 | 6.94 |
| … against an added line | 4.86 | 4.23 | 5.53 | 6.61 |
| … against a removed line | 5.39 | 3.85 | 5.21 | 7.32 |
| Selected text on the selection | 6.24 | 6.17 | 8.13 | 8.74 |

**Cited lines.** They keep the raised surface and the accent bar beside the line numbers, now along the whole range. The bar is the cue: the surface alone is only 1.13 to 1.28:1.

**Diff lines.** They keep their tint and their `+` or `-`. The sign is the cue.

**Rendered checks.** A small page, kept out of the production build, shows these states with the real `MonacoView` and `DiffView` components:
- plain code, a selection, cited lines, an added line and a removed line;
- a selection over cited lines, over an added line and over a removed line.

Cited lines and diff lines never overlap in the app, because the code panel shows no diffs.

Playwright opens the page in each theme using the installed Chrome and measures the drawn pixels: the selection and the bar must be at least 3:1 against what is beside them, and the diff signs must be there. This runs as its own command and its own CI step. The page is the kept example. No reference screenshots are committed, because fonts differ between Windows and the CI machine.

## Order of work

1. Context window, and the overview fix.
2. The 25 new questions, then the baseline on `qwen3:8b`.
3. Excerpts, claims and the checker, then the instruction wording.
4. **First measurement on `qwen3:8b`. The owner decides what to show when most claims are unverified.**
5. REST, stream, MCP and the app.
6. Selection, cited range and the rendered checks.
7. `qwen3:14b`: download with the owner's OK, baseline and final runs.
8. The support sample, the owner's 30, and the published numbers.

Step 6 doesn't depend on steps 2 to 4.

## Exit criteria

- Citations are checked on every completed answer, in the app, REST, the stream and MCP.
- Both shares are reported for both models: claims cited, and cited claims the code doesn't support.
- Held-out coverage, and claims per answer, are not below the baseline beyond noise. Invented names and refusals don't rise beyond noise.
- Chat with `qwen3:8b` runs fully on the GPU of the reference laptop, or the reason it doesn't is written down. The embedding model shares that memory, so this is confirmed in RIP itself.
- The rendered checks pass in all four themes, locally and in CI.
- A new ADR records the citation format and the check. The chat, MCP, frontend and evaluation docs are updated.

There is no target for the share of claims cited. The first measurement sets what can honestly be promised.

## Left to the builder

- Names, file layout inside `app/citations`, and exact model classes.
- The list of abbreviations and the definition-start patterns.
- How the Markdown renderer places the buttons and markers.
- The styling of the buttons, within the theme tokens and the AA rules.
- How pixels are read from a Playwright screenshot.
