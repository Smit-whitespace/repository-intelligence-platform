# Sprint 20 — Code Graph, Import Rules and Keys

> **Complete** (2027-01-01), released as v1.6.0.

## Sprint Objective

A developer who lets AI tools write code needs to know, before the commit, what the change may have broken and whether it broke a rule. The sprint gives RIP a graph of the code, in Python and TypeScript, and uses it for impact in review, written import rules, and a list of what uses a file. It also flags keys of a known shape in ordinary files.

A fifth use, adding code from the graph to chat answers, depended on an early test. **It failed, so that part is not built** (see [Results](#results)).

Design: [Code graph, import rules and keys](../superpowers/specs/2026-12-22-code-graph-design.md). Plan: [Code Graph, Import Rules and Keys](../superpowers/plans/2026-12-22-code-graph.md). Decision record: [ADR-0026](../adr/adr-0026-code-graph.md).

## Architecture Changes

- **A staged secret file always blocks the commit.** The review looks for secret files first and runs every later step on its own, so a step that fails is reported as "Did not run" and no longer hides the finding. Exit code of `rip review --staged`: 1 if anything blocks, else 2 if a check did not run, else 0.
- **Keys in ordinary files are flagged (RIP-S4).** A key of a known shape on an added line is found in any text file, generated files and very long lines included. Google, Stripe live and GitLab keys are new shapes, which RIP-S1, RIP-S2 and the masking for the review model know too. The report now says "Checked for keys only" for files without other rules, and "Not checked" only for files nothing reads.
- **The dependency map matches the code.** It said that Context Assembly and Repository depend on nothing, and left out Workspace, Citations, Review and LLM. It now names the files chat may not import, `indexer.py` and `service.py`, and the three pairs of folders that import each other.
- **Import rules are enforced for Python, TypeScript and JavaScript (RIP-B1 to B3).** `rip-rules.toml` says which files may not import which. The review reports an import that breaks a rule only if it is new, a rule that was loosened, and a rule that does not work. `rip boundaries` checks every tracked file and runs in CI. This repository has seven rules, and today's code keeps all of them. TypeScript is read with `tree-sitter`, which the hook loads only when a changed file is TypeScript or JavaScript. If it can't load, Python files are still judged and the check is reported as "Did not run".

- **RIP knows what uses what, in Python and TypeScript.** The graph joins the readers of tasks 5 to 10: definitions, imports, and the uses of a function, class, method or top-level name, also through classes that extend each other. It is built from the index or `HEAD`, never from a secret file, and only when something asks for it.
- **`rip review --staged --impact` lists the places a change may have broken:** what still uses something that was removed, and calls that no longer fit the new parameters. It names a caller that is changed in the working copy but not staged, and every file it could not read. It never blocks and never changes the exit code, and the hook does not load it.
- **The review and the hook warn when something removed is still imported (RIP-G1).** It names each staged Python, TypeScript or JavaScript file that still imports a name or a file that the commit takes away. It is a warning and never blocks. When RIP can't tell whether a file still gives the name, it says nothing.
- **The Review page and the MCP tool `review_staged_changes` show the impact list too,** with links to each place on the page, before the model gives its opinion. If the search fails or could not look at everything, RIP says so instead of calling the change safe. With a secret file staged it does not run.
- **The code panel has a Graph tab, and agents have two read-only tools,** `file_graph` and `find_usages`. They show what uses a file or one definition and what it uses, from one graph per project that stays in memory. An answer says when files are still being read, when it is from before the last edit, and when a list was cut. Agents wait up to 15 s for a graph that includes their last edit, the page up to 5 s.
- **RIP starts only the git that is installed.** On Windows, and since version 1.3.0, a `git.exe` at the top of a repository was run in its place, and a staged secret file was then not stopped. Found by the final review of this sprint; see [Final review](#final-review).

## Files Changed
| File | Action | Description |
|------|--------|-------------|
| `backend/app/review/engine.py`, `report.py`, `git.py`, `secrets.py`, `hook.py`, `help_text.py`, `opinion/change.py`, `backend/app/cli.py` | Modified | Secret files first; checks that did not run; exit codes; secret paths left out of every diff |
| `backend/eval/review/` | Modified | The measurements stop if a check did not run |
| `backend/app/review/keys.py` | Created | RIP-S4 |
| `backend/app/review/values.py`, `acceptance.py`, `models.py`, `engine.py`, `report.py`, `help_text.py` | Modified | Three new key shapes; notes for RIP-S4; what is checked for keys only |
| `frontend/src/features/review/ReviewPage.tsx`, `types/api.ts`, `rendered/states.tsx` | Modified | The page lists checks that did not run, and what is checked for keys only |
| `docs/reference/dependency-map.md` | Modified | Rewritten from the real imports |
| `backend/eval/benchmarks.py`, `holdout.py` | Modified | 10 frontend tuning questions; 12 held-out questions, named in `HOLDOUT_SPRINT_20` |
| `backend/tests/review/`, `backend/tests/eval/` | Modified | Tests for the above |
| `backend/app/graph/syntax.py`, `python_reader.py`, `backend/app/workspace/symbols.py`, `backend/tests/graph/` | Created / Modified | A reader that turns Python text into definitions, imports and uses of modules; `find_symbols` now uses it |
| `backend/app/review/index_files.py`, `git.py` | Created / Modified | Task 5: reads many tracked files from the index or `HEAD` in a few git calls, and never one that is or came from a secret file |
| `backend/app/graph/resolver.py` | Created | Task 6: follows a Python import to the project file it reaches, also through an `__init__.py` |
| `backend/app/graph/rules.py` | Created | Task 7: reads `rip-rules.toml`, matches paths, and finds new violations and loosened rules |
| `backend/app/review/import_rules.py`, `backend/app/cli.py`, `rip-rules.toml`, `.github/workflows/ci.yml` | Created / Modified | Task 8: RIP-B1 to B3 in the review, `rip boundaries`, this repository's rules, the CI step |
| `backend/app/graph/typescript_reader.py`, `pyproject.toml` | Created / Modified | Task 9: a reader that turns TypeScript and JavaScript text into definitions and imports, with `tree-sitter` |
| `backend/app/graph/aliases.py`, `tsconfig.py`, `packages.py`, `typescript_paths.py`, `backend/app/review/import_rules.py`, `rip-rules.toml`, `backend/eval/review/planted.py` | Created / Modified | Task 10: follows TypeScript imports, aliases and `index` files included, and applies the import rules to them; 14 planted cases for RIP-B1 to B3 |
| `backend/app/graph/uses.py`, `python_*.py`, `typescript_*.py`, `resolver.py`, `snapshot.py`, `service.py`, `edges.py`, `docs/architecture/backend/graph.md` | Created / Modified | Task 11: the uses in both languages, and the graph that joins them |
| `backend/eval/graph/`, `docs/development/validation.md` | Created / Modified | Task 12: compares the graph with mypy and the TypeScript compiler |
| `backend/app/graph/impact*.py`, `call_change.py`, `removed.py`, `guards.py`, `backend/app/review/impact.py`, `cli.py`, `help_text.py`, `backend/eval/graph/impact_history.py` | Created / Modified | Task 13: `--impact`, and its measurement over the history |
| `backend/app/review/removed_names.py`, `source_files.py`, `engine.py`, `git.py`, `report.py`, `backend/app/graph/module_names.py`, `python_lost_uses.py`, `python_star_names.py`, `python_made_names.py`, `typescript_made_exports.py`, `backend/eval/review/planted.py` | Created / Modified | Task 14: RIP-G1, and its planted cases |
| `backend/app/graph/views.py`, `service.py`, `snapshot.py`, `backend/app/api/routes/review.py`, `workspace.py`, `backend/app/mcp_server/server.py`, `impact.py`, `models.py`, `frontend/src/features/review/Impact.tsx`, `ReviewPage.tsx` | Created / Modified | Task 15: impact on the Review page and in MCP; the graph for the app and agents |
| `frontend/src/features/code/GraphView.tsx`, `CodePanel.tsx`, `stores/uiStore.ts`, `lib/api/queries.ts`, `endpoints.ts`, `types/api.ts` | Created / Modified | Task 16: the Graph tab |
| `backend/app/core/security/programs.py`, `backend/app/review/git.py`, `index_files.py`, `engine.py`, `acceptance.py`, `paths.py`, `backend/app/editing/validation.py`, `backend/app/graph/removed.py`, `versions.py`, `star_groups.py`, `resolver.py`, `typescript_reader.py` and others | Created / Modified | The final review's fixes |
| `backend/eval/review/timing.py` | Created | Times the whole command against an older version, on Python and TypeScript files |
| `docs/architecture/backend/review.md`, `retrieval.md`, `chat.md`, this report | Modified / Created | Documentation |
| `docs/adr/adr-0026-code-graph.md`, `docs/development/while-paused.md`, `docs/adr/README.md`, `adr-0023-ai-code-checks.md`, `docs/roadmap/README.md`, `docs/architecture/system-overview.md`, `evolution.md`, `docs/development/README.md`, `README.md` | Created / Modified | The decision record, the page for the pause, roadmap and overview |

## Vertical Slices

| Slice | Scope | Status |
|-------|-------|--------|
| 1 — Secret files | A staged secret file blocks even when another check, a git call or printing fails | ✅ |
| 2 — Questions, dependency map, early test for answers | Map corrected; 22 questions added; the test run and decided | ✅ (the answers part stops) |
| 3 — Key check | A key of a known shape in an ordinary file is flagged | ✅ |
| 4 — Import rules | A forbidden import in Python, TypeScript or JavaScript is reported before the commit, and `rip boundaries` checks all files | ✅ |
| 5 — What uses what | The graph lists the uses of a definition in both languages, measured against mypy and TypeScript | ✅ |
| 6 — Impact | `rip review --staged --impact` lists the places a staged change may have broken | ✅ |
| 7 — Removed but still imported | The review and the hook warn about it before the commit | ✅ |
| 8 — Impact in the app and for agents | The Review page and MCP show the list; two MCP tools answer what uses a file | ✅ |
| 9 — Graph tab | The code panel shows what uses a file, and opens each place | ✅ |
| 10 — Close | ADR-0026, the page for the pause, the final review and its fixes | ✅ |

## Results

### Key check

The limits, set before the measurement: every planted case caught, no false alarm in this history, at most 1 in the external diffs. **RIP-S4 meets them and ships.**

| Set | RIP-S4 | Other checks |
|---|---|---|
| Planted: 66 cases (50 before), 13 of them clean | Recall 1.000, 0 false alarms | All as expected |
| This repository's history | 0 findings in 249 commits | Same counts before and after, over the last 200 commits |
| External AI-written diffs | 0 findings in 119 diffs | Same counts before and after |

Keys in the external diffs were masked before they were saved, so this shows no false alarm on look-alikes, not how many real keys RIP-S4 finds.

**Speed.** One added line of 5 MB takes about 30 ms and a 5 MB change of ordinary lines about 55 ms. The first version took 620 ms and 710 ms; the patterns now begin with their fixed text, which Python skips to quickly. 200,000 random texts gave the same matches with the old and the new form. A line made to be slow can no longer hang the hook: the time grows in step with its length, and the slowest found takes under 0.3 s for 5 MB. Before, 200 KB of `-eyJ` took 5.5 s, and four times that for twice the length.

### Import rules: time of the hook

The limits, both against the code before tasks 3 to 8: at most 30 ms more without a rules file, and at most 0.5 s more for 20 Python files with rules. **Both are met.** The whole command, on 20 staged Python files in a clone of this repository, 20 runs taken in turns:

| Version | Median | Middle half | Against before |
|---|---|---|---|
| Before tasks 3 to 8, no rules file | 323 ms | 315-331 ms | – |
| Now, no rules file | 335 ms | 330-342 ms | +12 ms |
| Now, with six rules | 616 ms | 608-625 ms | +293 ms |

The change holds an import the rules forbid, so each run proves that they were applied. Earlier runs, with other work on the computer, gave 4 to 39 ms and 334 to 472 ms. The first version listed the files again before each read and once went over the second limit; now each version of the project is listed once.

With TypeScript (after task 10), on 10 Python and 10 TypeScript files, both limits are **still met**. The change holds a forbidden import in each language:

| Version | Median | Middle half | Against before |
|---|---|---|---|
| Before tasks 3 to 8, no rules file | 319 ms | 311-324 ms | – |
| Now, no rules file | 335 ms | 328-339 ms | +17 ms |
| Now, with seven rules | 748 ms | 740-754 ms | +429 ms |

A second run, after the corrections to task 10, gave +27 ms and +457 ms.

One very large file costs more: 1 MB of minified JavaScript takes about 1 second to read, and the version before the change is read too.

**Planted cases.** 14 for RIP-B1 to B3, in both languages: all 8 problems found, no false alarm on the 6 clean ones. The 66 older cases, the last 200 commits and the external diffs give the same results as before.

### The graph against mypy and TypeScript

The limits, set before the measurement: 95% of the listed uses are real in each language; 95% of real uses are found for functions, classes and TypeScript top-level names, and 90% for Python methods used outside tests. **All are met.** `python -m eval.graph --root ..` compares every use by file, line and definition.

| Python (402 files) | Graph | mypy | Precision | Recall |
|---|---|---|---|---|
| All uses compared | 16,901 | 16,917 | 99.99% | 99.90% |
| Functions | 6,699 | 6,698 | 99.99% | 100% |
| Classes | 3,926 | 3,926 | 100% | 100% |
| Constructors | 833 | 833 | 100% | 100% |
| Public methods outside tests | 644 | 659 | 100% | 97.72% |
| All methods outside tests | 1,294 | 1,311 | 100% | 98.70% |

| TypeScript (125 files) | Graph | TypeScript | Precision | Recall |
|---|---|---|---|---|
| All uses compared | 3,177 | 3,176 | 99.94% | 99.97% |
| Top-level names | 3,081 | 3,080 | 99.97% | 100% |
| Constructors | 14 | 15 | 100% | 93.33% |
| Calls of interface members | 0 | 151 | – | 0% |

**What this does not say.** The recall leaves out members of objects whose type, or a base of it, mypy or TypeScript does not know: 888 in Python, of which 277 have the name of a method here, and 237 in TypeScript, of which none. mypy cannot confirm imports, types and some uses in tests, so those are counted apart. The graph lists no uses of an interface's members in TypeScript, and this frontend has almost no classes, so its numbers say nothing about methods. This repository also states nearly all its types. In two other projects, measured with an earlier version (2026-12-23), the graph found fewer methods: 86% of the uses of public methods in httpx, which is **under the 90% asked for here**, and 78% of those of all methods in @tanstack/query-core.

### What a change may have broken

The limits, set before the measurement: the list is empty for at least 70 of the last 100 commits, and never longer than 20 lines. **Both are met:** 99 empty lists, and 9 lines at most.

As if the author had stopped after one file, each changed file was put alone on the version before it, over all 300 commits. In Python 56 places were listed, and the real commit changed 55 of them; the wrong one is a call with `**options`. In TypeScript 7 were listed, all changed by the commit. Of the places the commits changed, one real use was missed: a name in a string. The table is in [review.md](../architecture/backend/review.md).

**Time: met, with little room.** The limit is 5 s with files in the disk cache. On the finished code six runs took 4.3 to 5.0 s. On the code after task 14, six runs on a quiet computer took 3.9 to 4.2 s. Two hours earlier, on nearly the same code, four runs took 4.5 to 5.1 s, after a first one of 5.9 s. The command only runs when asked for, never in the hook. After 30 s it stops and names what it did not look at.

### Removed but still imported

The limits, set before the measurement: every planted case found, and no false alarm in this history, or the check does not ship. **RIP-G1 meets them and ships.** All 114 planted cases are as expected, with no false alarm on 30 clean ones. There is no finding on 342 commits of this repository. With each changed file staged alone there are 27, all in files the real commit had to change too.

The history alone would have passed the first version. The review, with about 170 small repositories made for it, found four shapes of false alarm, two kinds of file that were skipped in silence, one line that hung the hook for 40 s, and two missed forms. Two more rounds removed false alarms and gaps that the fixes had brought. The known limits are in [review.md](../architecture/backend/review.md#removed-but-still-imported).

**Time of the hook, after task 14** (the finished code is in exit criterion 8). 10 Python and 10 TypeScript files, five runs of 20 rounds on a quiet computer, against the code before tasks 3 to 14 (302 to 317 ms). All 20 comparisons are within the limits:

| Case | Added time | Limit |
|---|---|---|
| No rules file, nothing removed | -3 to +16 ms | 30 ms |
| No rules file, names removed | +302 to +323 ms | 500 ms |
| Seven rules, nothing removed | +208 to +236 ms | 500 ms |
| Seven rules, names removed | +359 to +396 ms | 500 ms |

On a busy computer the first case has gone over its limit (up to +48 ms).

### Early test for answers

**The question:** if the space that search leaves in the 4,000-token context is filled with the definitions the shown code uses, does the model see more of the files a good answer needs?

**The rule, set before the test:** go on only if the graph shows at least 3 more expected files than the best other version and loses at most 1.

Measured on the 44 tuning questions (34 backend, 10 frontend), which expect 87 files. The code is the frozen copy from Sprint 18, the graph is a prototype, and no chat model was used. The held-out questions were not used.

| What the model is shown | Expected files shown | Backend (of 66) | Frontend (of 21) | Lost against today |
|---|---|---|---|---|
| Today | 47 | 40 | 7 | – |
| Budget of 5,000 tokens | 48 | 41 | 7 | 0 |
| More search results in the space left | 53 | 46 | 7 | 0 |
| **Graph definitions in the space left** | **54** | 45 | 9 | 0 |

**Decision: stop.** The graph shows 1 file more than the best other version, not 3. The second part of the test, judged answers, was not run, and the answers part of the plan (Task 17) is dropped.

**How firm that is.** The result depends on what is added first. The versions in the first table were fixed before the first run. The other rows below were not the test and only show what other choices give; the smallest-first order for search was added after seeing the first results, so that search had the same choice as the graph.

| Order in which things are added | More search results | Graph |
|---|---|---|
| Best or first used first (the test) | 53 | 54 |
| Smallest first | 57 | 56 |
| First used first, only from files not shown yet | – | 56 |
| Smallest first, only from files not shown yet | – | 57 |

**So the decision is close, not clear-cut.** Two graph versions would have passed against the test's "more search results" by 3 or 4 files if they had been chosen as the test: those that add code only from files not shown yet. Smallest first, from any file, would also have passed by 3. The version tested was fixed before the first run because the design adds used code from any file, and it was not swapped after the results were seen. When each side gets its best order, they are level at 57. Filling the space left looks useful; these numbers do not show that it takes a graph.

**What this does not show.** It counts files shown, not better answers. A file counts even if only a few of its lines are shown. Whether more search results in the space left give better answers is not measured, and nothing in chat has changed.

**Checks on the numbers.** No question got zero search results. The test's copy of the context code matches the real one on all 44 questions at both budgets. Today's files match those saved by an earlier trial on all 34 older questions. A second script counted the files again and got the same totals. The first run showed some lines twice in the graph version; correcting that left its result at 54.

### The Graph tab on real code

Tried in the app on `backend/app/chat/service.py` and `frontend/src/lib/api/errors.ts`, in light and dark: all 31 places outside tests under "Used by" are real. The first load took 4.2 s. In this repository each of 308 imported files names all its importers; 13 files have more than 200 places and say so. On a made-up project of 6,564 files the whole graph took about 4 minutes, on a busy computer; most of that is parsing. Until then the tab shows what is known.

### Final review

Two reviewers read the whole branch. Everything they called critical or important was fixed and checked again:

- **Critical, and older than this sprint:** on Windows RIP started git by its bare name, and Windows looks in the current folder first. A hostile repository with a `git.exe` at its top could have it run, and a staged `.env` then went through. Versions 1.3.0 to 1.5.0 have this.
- **Secret files:** a low `diff.renameLimit` hid that a file came from a secret one; a secret file under a path that is not UTF-8, or in a submodule with `diff.submodule=diff`, was read.
- **The hook's time:** removing one line from an `__init__.py` with 1,500 re-exports took 11.5 s, a crafted line could stop it for minutes, and in a partial clone it downloaded files.
- **Wrong answers:** `import_module("config.settings")` counted as a name and could break an import rule by mistake; `--impact` called a member of a TypeScript object removed when it was only written in another way, and failed for Python too without the TypeScript parser.
- **The reviews of tasks 15 and 16** found that a file which is only imported looked unused, and that an agent could get an answer from before its last edit.

An automatic review of the pull request by Graphify, which read 66 of 188 files, found three more small faults, since corrected: in a damaged TypeScript file, imports after a self-closing tag inside an element of the same name, or on the line of the first backtick, were lost; and an empty impact list did not say so in its first line when some imports could not be followed. Its fourth point, a guard that raises only under an `if`, is as intended: when RIP can't tell, it reports the file.

## Exit Criteria

The ten criteria of the [design](../superpowers/specs/2026-12-22-code-graph-design.md#exit-criteria), as measured.

| Criterion | Result |
|-----------|--------|
| 1. With `.env` staged, the hook blocks when any later git call or step fails, printing included; when the parser is missing or ends the process; and with 1,000 secret files staged | **Met, mostly tested below the hook.** Tests of the review: each of 12 steps made to crash, every git call after the list of staged paths made to fail, the parser missing, 1,000 secret files. Tests of the command: the report can't be built or written, nobody reads the output, the parser ends the process. With a secret file staged the parser is never loaded, and import rules and RIP-G1 don't run. Through an installed hook and a real commit, the tests cover one crashing check, in both modes. 1,000 secret files were tried that way once by hand (2026-12-31): the commit was refused |
| 2. At least 95% of listed uses are real, in each language | **Met:** Python 99.99%, TypeScript 99.94% |
| 3. At least 90% of Python method uses outside tests are found, and at least 95% for functions, classes and TypeScript top-level names; published for each kind | **Met in this repository, missed in another.** Here: public methods 97.72%, all methods 98.70%, the rest 100%. In httpx, with an earlier version (2026-12-23), **86.2% of the uses of public methods**. No limit was set for two kinds that do worse: in TypeScript 14 of 15 constructor uses and none of 151 calls of interface members are found |
| 4. Over the last 100 commits, the impact list is empty for at least 70% and never over 20 lines | **Met:** 99 empty, 9 lines at most. That says little about finding places, since the authors had updated them all. With each file put alone on the version before it, over 300 commits, 56 places were listed in Python, 55 of them right, and only **7 in TypeScript**, all right; the last 100 commits have none in TypeScript |
| 5. Import rules: every form in the "counts" column is caught, no false alarm on the clean cases; this repository's rules pass and CI runs them; a rule whose target is renamed fails | **Met.** Each form has a test in both languages; 8 of 8 planted problems found, 6 of 6 clean cases silent; 7 rules, 0 broken; a renamed target gives RIP-B3, and `rip boundaries` exits with 2. CI runs the step |
| 6. Keys: every planted case caught, no false alarm in this history, at most 1 in the external diffs | **Met:** all caught, 0 findings in 249 commits and in 119 external diffs. Keys in those diffs were masked before, so this was not measured on real keys |
| 7. RIP-G1: every planted case caught, no false alarm in this history | **Met:** all 114 planted cases of the review are as expected, 0 findings in 342 commits. The first version also passed the history; the review still found false alarms in it, since corrected |
| 8. The hook takes at most 30 ms more with no rules file and nothing removed, otherwise at most 0.5 s more for 20 files; `--impact` takes under 5 s with files in the cache | **Met at full processor speed, with little room.** On the finished code, in four runs of 20: -10 to -20 ms, +304 to +340, +187 to +209 and +422 to +470 ms, and 4.3 to 5.0 s for `--impact` (six runs, the first the slowest). A fifth run fell into a slow spell of the computer, which also made the old code take almost three times as long, and missed the 0.5 s. While the processor ran at about half its speed, everything took about four times as long: up to 1.8 s more in the hook, and 19 s for `--impact`. There the code after task 14 was slower than the finished code in every case, so the last fixes cost no time |
| 9. Better answers, if built | **Not built.** The early test showed 1 more expected file, and the rule asked for 3. No answer was judged |
| 10. Ready to pause | **Open.** Done: without the parser everything else runs and the output says so; [one page](../development/while-paused.md) lists what can go wrong, the switches, and the open work with its commands. RIP-S4 and RIP-G1 are on because they passed, and have **no switch** of their own. To do: offer the owner the release and the hook for this repository |

## Validation Results

| Gate | Result | Notes |
|------|--------|-------|
| Ruff | ✅ All checks passed | `ruff check .` |
| MyPy | ✅ No issues | `mypy app eval`, 258 files |
| Pytest | ✅ 4,631 passed, 11 skipped | On Windows only. The skipped ones need links, file modes or a system that Windows does not offer here; the tests of the git fix for Linux and macOS are among them |
| Import rules | ✅ 7 rules, 0 broken | `rip boundaries` |
| Frontend | ✅ 411 passed | `tsc` and ESLint clean |
| Rendered checks (Playwright) | ✅ 144 passed | |
| Planted cases of the review | ✅ All found, no false alarm on 30 clean cases | `python -m eval.review` |
| CI | ✅ Backend and Frontend (rendered checks included) on PR #27 | The first run of this code on Linux. macOS is not tested |

## Known Technical Debt

- Hooks installed before this sprint keep the old wording until they are installed again. They still block on a secret file.
- A rename or copy too long for one git command on Windows is reported as "Did not run".
- Chat and Context Assembly, Chat and LLM, and LLM and Indexing import each other. They work, because each side imports a different file.
- If a `tsconfig.json` was broken before a commit, an old import that is not relative and leads to a forbidden file since that commit is not reported in the review, only by `rip boundaries`.

- A new folder in `backend/app/` is not covered by the rules for Repository and Graph until it is added to their lists in `rip-rules.toml`.
- A rule about files RIP can't read, such as Go, holds without checking anything. `rip boundaries` says "checked no Python, TypeScript or JavaScript file" but exits with 0.
- If the TypeScript parser crashes the whole process, the findings of that commit are lost, except that a staged secret file still blocks.

- `--impact` reads every source file on each run, so its time grows with the repository. Keeping what was read between runs would help most; that is a design decision.
- The graph misses more methods in code with few types (see [Results](#the-graph-against-mypy-and-typescript)).
- What was read for the graph is kept in memory for up to 20,000 versions of files, in the worst case about 1.4 GB, and is not freed when a project is closed.
- Each graph call over MCP walks the project again, 1.3 s here. About a quarter of that is needless work in `backend/app/repository/ignore.py`, which slows the other workspace tools too.
- The MCP impact list limits places and names, but not the number of entries, tests and files that were not read.
- The limit of 5 s for a TypeScript file holds for each check and each version of it. One damaged file took 7.5 s in the hook.
- In a partial clone, a changed file that the clone does not have is not checked. The Review page shows only how many, the command names them.
- The Graph tab was not tried with a screen reader.

## Deferred Work

- **More search results in the space left:** 6 to 10 more expected files shown on the tuning questions. It would need its own measurement of answers.
- **A larger budget:** a separate decision, as the design says. At 5,000 tokens it shows 1 more expected file.

## Lessons Learned

- Give every version the same freedom. The order in which code is added moved the result by as much as the difference being measured, so an order tried for one version must be tried for the others.
