# Code graph, import rules and keys (Sprint 20)

**Date:** 2026-12-22, third version
**Status:** approved by the owner on 2026-12-22, including the changes to earlier decisions. Five reviewers attacked the first version and a sixth the second; [What the review changed](#what-the-review-changed) lists the results.
**Binding text:** [RIP Direction](2026-11-28-rip-direction-design.md), "code graph". [ADR-0023](../../adr/adr-0023-ai-code-checks.md) for the commit hook.
**After this sprint:** development pauses (owner, 2026-12-17).

## Intent

A developer who lets AI tools write code needs to know, before the commit, **what the change may have broken** and **whether it broke a rule**. Today RIP reads a change alone. It can't say who else uses the function that changed, and the project's import rules live in a document that nobody checks.

The sprint gives RIP a graph of the code, in Python and TypeScript, and uses it in five places:

1. **Impact:** review shows the places a change may have broken.
2. **Import rules:** a check enforces rules about which part may import which.
3. **Keys:** a check flags a real-looking key added to an ordinary file.
4. **Graph tab and agents:** the code panel and MCP show what uses a file and what it uses.
5. **Answers:** code that the shown code uses directly is added, if an early test shows it helps.

In the terms of the trust layers, 2 and 3 turn signs (someone must remember) into gates (a program checks). 1 and 4 are receipts: a file and line to check yourself.

## Fix first: a staged secret file can get through

Found while reviewing this design, and reproduced on the current code. RIP promises that a staged secret file always blocks (ADR-0023). It doesn't in two cases, because the hook reads exit code 2 as "RIP did not run" and lets the commit through:

- **Something later crashes.** Any check, a git call, reading example files or printing the report.
- **Many secret files are staged.** With 600 of them and no crash, RIP exits 2 with "git was not found on PATH". The likely cause is that every secret path goes on one git command line, which becomes too long for Windows.

This sprint adds a parser to that path, so the fix comes before anything else:

- Right after listing the staged paths, before any other git call, RIP decides whether a secret file is staged. If one is, the exit code is 1 whatever happens later. If the report can't be built, RIP prints only the RIP-S3 lines.
- If a secret file is staged, nothing that loads a parser runs. The output says "not run: a staged secret file already blocks this commit".
- A long list of secret paths is handled in batches, and a command that is too long is no longer reported as a missing git.
- Every other check, with the preparation it needs, runs in its own error handler.
- The hook still fails open when RIP can't start or can't list the staged paths, as ADR-0023 decided. A crash of the parser's native code with no secret file staged also ends that way. The docs say so.

**When a check did not run.** The exit code is 1 if anything blocks, otherwise 2 if a check did not run, otherwise 0, with or without `--block`. The hook already lets 2 through with a message, so a broken check never stops a commit and never looks like a pass. The report gains `not_run`, a list of check and reason, where the reason is an error type or a fixed sentence and never the exception's text. The text output, `--json`, MCP and the Review page all show it, and the page puts it above the number of findings.

## Evidence

Measured on 2026-12-22 with throwaway prototypes, on this repository.

**The graph**

| Question | Result |
|---|---|
| Can it be read fast enough? | Python: 306 files in 0.7 to 1.7 s. TypeScript: 122 files in about 1.2 s |
| Is what it lists real? | Yes. Compared with mypy and the TypeScript compiler, no wrong use in 6,427 (Python) and 2,480 (TypeScript) |
| Does it find TypeScript uses? | 99.7% for top-level names. Members of objects and stores are not found |
| Does it find Python method calls? | From names alone, 43% of those outside tests. Using the types the code states, about 98% |
| Why does that matter? | From names alone, 36 of 43 public methods changed in 98 past commits would have shown "no use found" though nearly all have users |
| Must scopes be respected? | Yes. Matching names without scopes gave 672 wrong uses of 9,621 |

The 98% comes from a prototype written for this repository. Code with fewer type annotations will gain less.

**Impact**

| List shown | Commits that print something, of 146 | Length |
|---|---|---|
| Every use of everything changed | 126 | median 16 lines, up to 106 |
| Only changed calls that the commit did not update | 22 | median 4 to 5 lines, up to 11 |

**Import rules.** Today's code obeys the core rules: chat never imports the index-writing code, retrieval and indexing don't import each other's services, and storage imports only `core`. The dependency map is what is wrong. It says Context Assembly and Repository depend on nothing, and both import other parts.

**Keys.** The seven known key shapes gave 0 hits in the 157 commits (of 243) that add ordinary code. That only shows the true rate is probably below 2 per 100. Guessing from names such as `token` gave 6 hits there and 15 in the 119 external diffs, mostly noise.

**Answers**

| Question | Result |
|---|---|
| How often is an expected file not shown? | Held-out: 14 of 48. Tuning: 26 of 66 |
| How many does the shown code use directly? | Held-out: 5 of the 14. Tuning: 9 of 26 |
| How many of the 5 fit in the space search leaves? | 2. Two are classes of 2,259 and 4,989 tokens, and the whole budget is 4,000 |
| Would something simpler work? | Perhaps. Search had already found 2 of the 5, and the budget cut them |
| What is the most this can gain? | 5.0 points of held-out coverage, and about 1.9 without pushing search results out. Two runs of one version differ by 1.7 to 4.8 |

So the answers part may not be worth building. The sprint finds out cheaply first (see [Early test](#early-test-for-answers)).

## Goals

- Before a commit, the developer sees the places that still use something this commit removed, or that call something whose parameters changed.
- An import that breaks a written rule is caught by a program, in the hook too.
- A key of a known shape added to an ordinary text file is caught.
- Everything the graph says can be checked in one click, and it says when it may be incomplete.
- RIP can be left alone for months after the sprint.

## Non-goals

- **Guessing types the code does not state.** Types that are written down are used.
- Languages other than Python, TypeScript and JavaScript. They are listed as not covered.
- A graph database, or a graph file on disk.
- Judging whether a change is risky. The graph lists; the developer judges.
- General secret scanning. gitleaks and detect-secrets stay the recommendation.
- Report mode, pull request review, a drawn picture of the whole repository.

## Anti-goals (failure even if it works)

- **A list nobody reads,** because it shows what was touched and not what may be broken.
- **Claiming completeness.** "Nothing uses this" is never said.
- **A rule that has silently stopped working.**
- **A gate with no proper way through,** so that people use `--no-verify` and lose every check.
- **A slower hook.**
- **Extra code in answers that pushes out what search had right.**

## What the developer sees

### Impact in review

`rip review --staged --impact`, the Review page and the MCP tool `review_staged_changes`.

```
CHECK THESE: something changed and these places were not updated

  ChatService(...) now requires "citation_checker"     backend/app/chat/service.py
      backend/tests/api/test_workflows.py:191
      backend/tests/chat/test_service.py:277
      Already updated in this commit: 1 place

  count_tokens was removed                             backend/app/core/tokens.py
      backend/app/context_assembly/service.py:19       imports it; 1 more use in this file

15 other definitions changed inside only; 41 places use them. --impact=all lists them.
Test files that import the changed files: 4 (--impact=all lists them)
This list may be incomplete: RIP cannot follow every call.
```

When there is nothing to check:

```
Uses of the changed code: nothing removed is still used, and no call needs to change.
1 definition changed inside only; 1 place uses it. --impact=all lists it.
This list may be incomplete: RIP cannot follow every call.
```

What goes where:

| Change | Shown as |
|---|---|
| Removed or renamed, still used | Listed first |
| A required parameter added, or a parameter removed, renamed or moved, and a use this commit did not touch | Listed |
| A method that others override or that overrides another (`VectorStore.search` and its implementations) | Same rules, and the related definitions are listed with "through `VectorStore`" |
| A new optional parameter, or only the body changed | One count line |

- A change to `__init__` counts as a change to calling the class.
- If the old file still offers a removed name through an import, it was not removed.
- **The list is at most 20 lines,** headings included, with at most 8 places per definition. The rest is counted, and `--impact=all` lifts both limits. For a removed name, the import line is the place shown. For changed parameters, calls are shown and imports are not.
- A place that is already fixed in the working copy says "fixed in your working copy, not staged".
- A function called by a framework (`@router.post`, a tool, a fixture) says so.
- **It never blocks and never changes the exit code,** even if it fails.
- `--impact --json` adds `impact` and `impact_error` beside the report. The page has a "Show all" button in place of the `--impact=all` text.
- Only names, paths and lines are shown, never code, so no secret value can appear.

### In the hook: removed but still used

`--impact` is a flag because building the graph on every commit would slow the hook. But a check that waits to be asked is only a sign. So the hook does the cheapest and surest part by itself:

```
RIP-G1  backend/app/context_assembly/service.py:19   uses count_tokens, which this commit removes from backend/app/core/tokens.py
```

It runs only when a top-level definition disappears: git searches for the name, and only matching files are parsed to confirm the import. It warns and never blocks. In 146 past commits it found no true case and one false alarm, which the "still offers the name" rule removes. Committed history has already been fixed, so that understates its value. Planted cases decide whether it ships.

### Import rules

A file `rip-rules.toml` at the top of the repository:

```toml
[[rule]]
name = "Chat never indexes"
files = ["backend/app/chat/**"]
cannot_import = ["backend/app/indexing/indexer.py", "backend/app/indexing/service.py"]
except = []
reason = "ADR-0012"
```

```
RIP-B1  backend/app/chat/service.py:23   indexer.py is not allowed here by your rule "Chat never indexes" (ADR-0012)
```

**In a review,** RIP compares each changed file before and after, following renames. It reports an import that breaks a rule now and did not before. Judging only added lines, as the first version said, misses a file moved into a restricted folder. It warns, and blocks with `--block`.

**`rip boundaries`** checks every file git tracks:

```
2 rules, 0 broken.
  Chat never indexes      checked 14 files
  Storage stands alone    checked 6 files
1 import could not be followed:
  frontend/src/app/main.tsx:5   "@/assets/styles.css"
```

| Exit | When |
|---|---|
| 0 | Every rule holds |
| 1 | A rule is broken |
| 2 | No rules file, a rules file that is wrong, or a file under a rule's `files` that could not be opened or parsed. In CI, none of these may look like a pass. If a rule is also broken, the exit is 1 and both are printed |

A file that was read only in part, because the TypeScript parser can't read some valid code, is checked as far as it was read and named in the output. It does not change the exit code (decided while building, Task 10).

`rip boundaries --init` writes a commented file with one switched-off example. It never invents a rule.

**Changing the rules**

- **RIP-B2, a rule was loosened.** Judged by effect, not by text: this commit's renames are followed, and if the old rules forbade a file from importing another and the new rules allow it, the rule is named. Replacing a renamed path, splitting a rule or editing a comment is silent. Deleting the rules file is RIP-B2.
- **RIP-B3, a rule does not work:** unreadable file, unknown or missing key, or a path in `files`, `cannot_import` or `except` that matches no staged file. That last one catches a rule that died because its target was renamed. A file with no active rule, which is what `--init` writes, is only mentioned in a review and never blocks; `rip boundaries` still exits 2.

**How before and after are compared**

- Both versions of a file are judged by the same set: the old rules plus the new ones. So a loosened rule can't hide the import it was loosened for.
- An import is identified by its file, its target and the name, with this commit's renames applied. Reformatting or renaming never makes an old violation look new.
- When a rule is added, the hook doesn't report imports that were already there. `rip boundaries` does.
- The hook can't see an unchanged file that starts to break a rule because an `__init__.py` or `index.ts` changed. `rip boundaries` in CI catches it, and this is documented.

**What counts as an import**

| Counts | Does not, and is documented |
|---|---|
| Any import statement, inside a function, under `TYPE_CHECKING`, or `import type` | A name passed on by an ordinary third file |
| `require("…")`, `import("…")`, `importlib.import_module("…")` with a fixed string | A name built at run time, `exec` |
| `from app import indexing`, then `indexing.indexer.X` | |
| A name passed on by `__init__.py` or `index.ts`, followed to its real file | |

Relative or alias imports that can't be followed are listed by path and line, and so are files whose syntax can't be read. In a review they never block, and `--json` has them as `not_followed`. In `rip boundaries`, an import that can't be followed does not change the exit code. No rules file means the hook runs nothing and says nothing.

### Key check

```
RIP-S4  config/app.yaml:12   looks like a real key or token: sk-p…(51 chars)
        Move it to an environment variable. If it was ever pushed, replace the key.
```

- **Known shapes only:** the seven RIP has, plus Google API keys, Stripe live keys and GitLab tokens. The three new ones join the shared list, because RIP recognises none of them today: they pass in tests and example files, and are sent to the review model unmasked. RIP-S1, RIP-S2 and masking gain them too.
- **Every added text line** outside tests and example files, which RIP-S1 and RIP-S2 cover. The "Not checked" lines become "Checked for keys only". Keys land in YAML and JSON as often as in code. Generated files and very long lines are included, so padding can't hide a key.
- **Stricter than the shapes RIP uses for masking,** which stay broad:
  - a value containing a placeholder word is skipped (this is new; RIP-S1 and RIP-S2 don't do it, and gain only the three new shapes);
  - `sk-…` needs a digit and a capital letter, because CSS class names match today;
  - a private key header needs key material after it.
- Google's shape is also used for Firebase web keys, which are public by design. The message says so.
- RIP's own check rules and their tests stay excluded by path, as now. This is documented.

### Getting past a finding properly

The first version left no way to commit a rules change under `--block`, except `--no-verify`, which skips the secret-file check too.

| Finding | Blocks with `--block` | Way through |
|---|---|---|
| RIP-S4, RIP-B1 | Yes | A note with a reason, then `--accept-reviewed`, as today. In a format without comments (`.json`, `.ipynb`, `.csv`), `--accept-reviewed` alone. The finding stays in the report |
| RIP-B2 | Yes | `--accept-reviewed` or `RIP_ACCEPT_REVIEWED=1`. No note, since a deleted file can't hold one |
| RIP-B3 | Yes | Fix the rules file |
| RIP-G1 | No | – |

In files the older checks don't examine, a note counts only if it matches a RIP-S4 or RIP-B1 finding. Any other is ignored, so documentation can quote the syntax.

`rip boundaries` ignores notes. A lasting exception goes in `except`, where a reader of the rules sees it.

### Graph tab

The code panel gets two tabs, **Code** and **Graph**:

```
 chat/service.py     Show: [ Whole file ▾ ]

 Used by 4 places (may be incomplete)
   api/routes/chat.py            73  165  235
   dependencies/providers.py     254
   Tests: 2 files ▸

 Uses 6 project files
   citations/checker.py          CitationChecker
   indexing/retrieval_service.py RetrievalService
```

- Two lists, one above the other. The panel is about 550 px wide on a laptop, too narrow for the three columns of the first version.
- A line number opens that file at that line, in the Code tab. The picker narrows both lists to one function or class.
- It answers: who uses this, can I delete it, and which tests import it.
- An unsupported or partly read file says so.
- Real lists and buttons, usable by keyboard and screen reader, in the existing kit and themes.

### For AI agents (MCP)

Two read-only tools: `file_graph(path)` and `find_usages(path, name)`. Both are bounded, carry the same "may be incomplete" sentence and list what was not read.

An agent can also see RIP-B1 and RIP-S4 through `review_staged_changes` and edit until they stop. ADR-0025 gave agents the pattern findings without discussing this. ADR-0026 records it as an accepted risk.

### Better answers, if the early test passes

RIP adds the definitions that the shown code uses directly. They get excerpt labels like all other code, so citations work unchanged. Nothing new appears in the UI.

- **Search results are placed first, exactly as today.** Added code only uses the space left. A test proves that the search excerpts are the same with the feature on and off.
- A definition too large for that space is shortened to the used method or its signature, or skipped.
- Lines already shown are not added again.

## How it works

**One new package, `backend/app/graph/`, in two layers.**

| Layer | Holds | May load |
|---|---|---|
| Light | Readers, import resolver, rule matching | Standard library and `core.security`; `tree-sitter` only when a TypeScript or JavaScript file is read |
| Full | The graph and its questions | Also `repository` and `core` |

The hook uses only the light layer. RIP's ignore rules load `pathspec` and its models load `pydantic`, which cost about half a second and a second, so neither may reach the hook. A test runs a real staged review with a rules file and checks which modules were loaded.

**Readers,** one per language: text in; definitions, imports, exports and uses out, each with its line. They follow the language's scope rules, so a parameter that shares an imported name is not a use. `find_symbols` uses the same Python reader.

**Resolver.**

- *Python:* absolute and relative imports, and source roots such as `backend/`. A method call is followed when the type is stated: an annotated parameter, `self._x` set from one, an annotated or constructed local, a return annotation, an annotated field. `X | None` and `Annotated` are unwrapped. Conflicting assignments mean unknown. Inherited methods and overrides follow base classes in the repository. Test fixtures and `monkeypatch` strings are followed too.
- *TypeScript:* relative paths, `index` files, re-exports, `lazy(() => import())`, members of a top-level object such as `api.x`, and aliases. Aliases come from the nearest `tsconfig.json` or `jsconfig.json`, **following `references` and `extends`**. This repository's 231 `@/` imports depend on that, because its alias is in `tsconfig.app.json`. Comments and trailing commas are allowed.

No project code or configuration is ever run.

**Snapshots.** A graph is built from a map of path to text, and never changes once built. `HEAD`, the index and the working copy are separate maps, so they can't be confused. Readings are cached by the file's content, so they can't be stale.

- **Impact looks at what will be committed.** It compares `HEAD` with the index and looks for uses in the index, for every file. Otherwise a caller that was fixed but not staged would look fine and the commit would be broken. RIP-G1 searches the index too, so both agree. Untracked files are not looked at, and the output says so.
- A removed name is looked up in `HEAD`, because it no longer exists in the staged code.
- A renamed file is compared with its old path. With no `HEAD`, everything is new.

**Reading files.** The graph is handed a file source and opens nothing itself. In the app and MCP that is the workspace, which already refuses secret names, links that leave the project and oversized files. The commands read only git's index and history, and never request a secret name or a link. One exception: `rip boundaries` reads `rip-rules.toml` from the working copy, so a new rules file can be tried before it is staged. Staged and `HEAD` content comes from one `git cat-file --batch`: reading 20 files took 0.02 s that way and 0.4 s one by one.

**In the app and MCP.** One shared graph that survives a model change, one build at a time per project, a finished graph swapped in whole, and a limit on how many projects are kept. Building stops after 15 seconds, says how many files are missing and continues in the background. A command builds once and never continues in the background. `rip boundaries` has no time limit.

**The Review page** gets an `impact` event after `checks` and before the model is asked, so the pattern report is never delayed. It is sent even when there is nothing for the model to read, as with a pure rename. If impact fails, it says so there, and the checks and the model's opinion are unaffected. MCP has separate `impact` and `impact_error` fields for the same reason.

**New REST route:** `GET /api/v1/workspace/graph?root_directory=…&path=…&name=…`, read-only, for the Graph tab. Its answer and both MCP tools say whether the graph is complete and how many files are missing. The tab asks again every 2 seconds until it is.

**Dependency direction.** Review, chat, workspace, the API and MCP may use `graph`. It never imports them.

**New dependencies:** `tree-sitter` 0.27.0 and `tree-sitter-typescript` 0.23.2, about 3 MB, prebuilt for Windows, no network use. The second is MIT. The first leaves its licence blank in the installed metadata, so it is confirmed before it is added.

## Earlier decisions this changes

ADR-0026 records these. **Approving this design approves them.**

| Decision | Now | Why |
|---|---|---|
| ADR-0023: no code is parsed in the commit checks ("rejected by the owner") | Changed files are parsed if a rules file exists. Files that mention a removed name are parsed for RIP-G1 | Patterns can't judge relative paths, aliases and imports over several lines |
| ADR-0023: RIP does not scan ordinary code for credentials | Known key shapes on added lines are flagged | Pasting a key into ordinary code is the same mistake as pasting it into a test |
| ADR-0023: MCP must not let an agent tune its code against the checks | Agents see every finding, RIP-B1 and RIP-S4 included, and can edit until they stop | For these two, the edit that stops the finding is usually the fix. Splitting a key over two strings also stops it, and that is documented |
| ADR-0012: search, assemble, generate | A step between search and assembly, only if the answers part ships | – |
| AI_INSTRUCTIONS.md: no new dependencies, no API contract changes | Two packages; new fields, one route and two tools. Nothing existing changes | – |

## Measured

**Graph.** Every use the graph lists or misses, against mypy and the TypeScript compiler as development-only checks. Plus a sample checked by eye, split into functions, classes, constructors, public methods and interface methods. Planted cases cover shadowed names.

**Impact.** A planted case where a caller is fixed but not staged. Then the past commits that changed a name or parameters and also changed another file that uses it: about 23 in Python, TypeScript counted first. Reported as places found of places changed, with the misses by cause.

**Import rules, keys, RIP-G1.** Planted cases, clean cases, this repository's history and the 119 external diffs. Credentials in the external diffs were masked before saving, so they show false alarms on look-alikes only. The Sprint 16 sets are run again.

### Early test for answers

Run in step 2. The graph version uses the throwaway prototypes behind this design's evidence, saved in the git-ignored `.eval-runs/sprint-20/prototypes/`. They are never shipped. If they can't handle the frontend questions, the test and step 10 wait until after step 7. The tuning set has no frontend file today, so at least 10 frontend questions are added first.

1. **Minutes, no chat model.** On the tuning set, compare four versions of what the model is shown: today's; a 5,000-token budget; more search results in the space left; graph definitions in the space left. **Stop unless the graph shows at least 3 more expected files than the best of the others and pushes out at most 1.**
2. **About 30 minutes, `qwen3:8b`.** On the questions whose context changed, answer with today's, the best other version and the graph's, twice each. Judge pairs without knowing which is which. **Stop unless the graph's answers are judged better more often than worse against both.**

If it stops, the answers part is dropped and the result is published. A larger budget is then a separate decision.

If it goes ahead, the full measurement uses three arms (today's, the best other version, the graph) from one frozen copy of the code. From logged times that is about 0.7 h on `qwen3:8b` and 4.8 h on `qwen3:14b`, and 14B runs only if 8B passes.

New held-out questions (at least 12, half about the frontend) are written before anyone runs search on them. They check for harm; 12 are too few to prove a gain. The old 40 have been inspected, so results on them say "on inspected questions".

### Exit criteria

1. **Secret files:** with `.env` staged, the hook blocks when any later git call or step fails, printing included; when the parser is missing or kills the process; and when 1,000 secret files are staged.
2. **Graph is right:** at least 95% of listed uses are real, in each language.
3. **Graph finds enough:** at least 90% of Python method uses outside tests, and at least 95% for functions, classes and TypeScript top-level names. Published for each kind.
4. **Impact is readable:** over the last 100 commits here, the default list is empty for at least 70% and never over 20 lines.
5. **Import rules:** every form in the "counts" column is caught, with no false alarm on the clean cases. This repository's rules pass, and CI runs them. A rule whose target is renamed fails.
6. **Keys:** every planted case is caught, with no false alarm in this history and at most 1 in the external diffs. Otherwise RIP-S4 does not ship.
7. **RIP-G1:** every planted case is caught, with no false alarm in this history. Otherwise it does not ship.
8. **Speed:** the hook's median over 20 runs rises by at most 30 ms for a commit with no rules file and nothing removed. Otherwise it adds at most 0.5 s for 20 files here. `--impact` takes under 5 s when files are already in the system's cache.
9. **Answers, if built:** on the old 40, mean coverage counting cited files rises by at least 3 points on `qwen3:8b` and rises on `qwen3:14b`, over two runs. The graph also beats the best other version in blind judging. Concept coverage, strict coverage, refusals and invented names do not get worse by more than Sprint 18's run-to-run noise. Otherwise it is off by default, and the docs say so.
10. **Ready to pause:** see below.

### Ready to pause

- Each part is either on because it passed, or off with one documented setting.
- If the parser can't load, everything else runs and the hook says that TypeScript imports were not checked.
- One page lists what can go wrong with nobody watching: parser versions, key formats, new Python or TypeScript syntax, folders renamed under a rule. It says how to turn each part off.
- Open work is listed with the command that resumes it, Sprint 19's unfinished `qwen3:14b` run included.
- The release and installing the hook in this repository are offered to the owner. The hook is not installed here today.

## Order of work

Each step works, is tested and has its docs before the next begins, so the sprint can stop at any of the marked points.

| # | Step | Why here |
|---|---|---|
| 1 | Fix the two ways a staged secret file gets through | It is a bug today |
| 2 | Correct the dependency map; add questions; early test for answers | Decides whether step 10 exists |
| 3 | Key check | Small and independent |
| 4 | Python reader and resolver, snapshots, batched git reading | Everything rests on it |
| 5 | Import rules for Python, `rip boundaries`, CI | First real use |
| 6 | TypeScript reader and resolver; import rules for TypeScript | Same interface |
| 7 | Measure the graph | Before anything shows it |
| 8 | RIP-G1 and `--impact`. **Stop point: the pre-commit story is complete** | Needs correct uses |
| 9 | Impact on the Review page and in MCP, the two MCP tools **(stop point)**, then the Graph tab **(stop point)** | Same answers, new surfaces |
| 10 | Answers, only if the early test passed | Riskiest, blocks nothing |
| 11 | ADR-0026, "ready to pause" page, roadmap, freeze report | – |

This is larger than Sprint 19, which had one feature on three surfaces.

## Approaches considered

| Approach | Trade-off |
|---|---|
| Use Graphify over MCP | Ready now, more languages. A hosted service, so code would leave the machine, against ADR-0001 |
| Python only | A smaller sprint. The frontend stays invisible |
| mypy and the TypeScript compiler inside RIP | Finds more calls. Needs Node and the project's packages on every user's machine. Used during development only, to check RIP's graph |
| **RIP's own graph: `ast` and `tree-sitter`, using stated types** (chosen: the owner asked for both languages) | Works offline from one install. Can't follow what the code does not state |

## What the review changed

| Objection | Result |
|---|---|
| A crash, or many secret files at once, lets `.env` through | Both confirmed on today's code. Fixed first |
| A caller fixed but not staged looks fine | Accepted. Impact reads the index |
| The new key shapes would reach the review model unmasked | Confirmed. They join the shared list |
| Repairing a dead rule would count as loosening it | Accepted. Loosening is judged by effect |
| Impact lists everything touched | Accepted. Only what may be broken is listed |
| Most method calls are invisible | Accepted. Stated types are now followed |
| The `@/` alias would not resolve | Confirmed. References are followed |
| A moved file or edited import escapes the rules | Accepted. Before and after are compared |
| Rules die silently when a target is renamed | Accepted. RIP-B3 |
| A rules change can't be committed under `--block` | Confirmed. `--accept-reviewed` clears it |
| The answers test could not detect the possible gain | Accepted. Early test, a third arm, blind judging |
| Impact only on request is a sign | Partly. The surest part runs in the hook (RIP-G1); the full list stays a flag, for speed |
| Three columns are too narrow | Accepted. Two lists |
| Print a ready-made `pytest` command | Rejected. The working folder and runner differ by project, and a wrong command is worse than a path |
| Add a "find a function" box to the app | Rejected for this sprint. Agents have `find_usages`; the tab starts from an open file |
| Drop the answers part now | Rejected. The owner asked for it, and the early test costs under an hour of running time |

## Left to the builder

- Names inside `graph`, and how source roots are inferred when a repository has no obvious one.
- The exact patterns for the three new key shapes, from the providers' published formats.
- The matching rules for `**` in `rip-rules.toml`. Python 3.12 has no built-in for it, so they are written down and tested.
- The Graph tab's spacing and empty states, within the existing kit.

## Decisions

The owner decided: all five parts; Python and TypeScript; the pause. The rest are Claude's proposals.

| Decision | Why | Cost to change |
|---|---|---|
| Impact lists only what may be broken | 22 of 146 commits instead of 126 | One filter |
| RIP-G1 runs in the hook, warning only | The surest finding should not wait to be asked for | Remove one check |
| Rules run in the hook when a rules file exists | A rule checked only on request is still a sign | Small |
| Rules live in a committed `rip-rules.toml` | The team and CI share them; `.rip/` is private | File name only |
| Keys are looked for in every text file | They land in YAML and JSON too | One condition |
| Recall floors of 90% and 95% | The prototype reached 98% and more; the floor leaves room | One number |
| No graph on disk | It builds in seconds, and a stored graph can go stale | Medium |
