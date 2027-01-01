# ADR-0026: Code Graph, Import Rules and Keys

**Status:** Adopted (amends ADR-0023)

**Context:**

A developer who lets AI tools write code needs to know, before the commit, what the change may have broken and whether it broke a rule. Until Sprint 19 RIP read a change alone. It could not say who else uses a function that changed, the import rules of this repository stood in a document that no program checked, and a key pasted into an ordinary file was not seen.

Constraints from earlier decisions: RIP works offline on one machine (ADR-0001); secret-like files are never read, and the commit hook loads only the review code and the standard library (ADR-0023); "cited" and similar words say no more than what was checked (ADR-0024). Design: [Code graph, import rules and keys](../superpowers/specs/2026-12-22-code-graph-design.md). How it works: [Code Graph](../architecture/backend/graph.md) and [Review](../architecture/backend/review.md).

**Decision:**

- **RIP builds its own graph of Python, TypeScript and JavaScript,** in `backend/app/graph/`. It lists which places use a function, class, method or value. It reads text only: Python with Python's own `ast`, TypeScript and JavaScript with `tree-sitter`. Nothing of the project is run, installed or imported, and no model or network is used.
- **A wrong use is worse than a missed one.** Method calls are followed only where the code states the type of the object, or makes it plainly. Where the code says nothing, or two different things, the graph lists nothing. So every list of uses ends with "This list may be incomplete: RIP cannot follow every call.", and RIP never says that nothing uses something.
- **The graph is never saved to disk.** It is built when something asks, from the staged files or `HEAD` for the commands, and through the workspace for the app and MCP. What was read from a file is kept in memory by its content, so it can't be out of date.
- **Two layers.** The light files (readers, import resolver, rules) may be loaded by the hook. They use the standard library, and `tree-sitter` only when a TypeScript or JavaScript file is read. The service for the app and MCP is kept apart. A rule in `rip-rules.toml` and a test of the real command guard this.
- **Import rules are a file in the repository.** `rip-rules.toml` says which files may not import which. The review reports an import only if it did not break a rule before the change (RIP-B1), a rule that was loosened (RIP-B2), and a rule that does not work (RIP-B3). `rip boundaries` checks every tracked file and runs in CI. Without the file, nothing runs.
- **Keys of a known shape are flagged in every text file (RIP-S4).** RIP does not guess from names such as `token`.
- **Something removed but still imported gives a warning in the hook (RIP-G1).** It never blocks.
- **The full list of places a change may have broken is shown on request:** `rip review --staged --impact`. It lists only what may be broken, at most 20 lines, and never code. It never blocks and never changes the exit code. The Review page and the MCP tool `review_staged_changes` show the same list, and the hook never builds it.
- **The code panel has a Graph tab, and agents get two read-only tools,** `file_graph(path)` and `find_usages(path, name)`. They are bounded, say that they may be incomplete, and name what was not read.
- **A staged secret file is looked for first.** It blocks the commit whatever fails later, and nothing that loads a parser runs beside it. A check that fails is reported as "Did not run". Exit code: 1 if anything blocks, else 2 if a check did not run, else 0.
- **Two new dependencies,** both pinned and both under the MIT licence: `tree-sitter` 0.27.0 and `tree-sitter-typescript` 0.23.2.

**What this changes in ADR-0023:**

| ADR-0023 said | Now | Why |
|---|---|---|
| No code is parsed in the commit checks ("Rejected by the owner") | Changed files are parsed if there is a `rip-rules.toml`. For RIP-G1, files that may have lost a name and files that say a removed name are parsed. The older checks still use patterns only | Patterns can't judge relative paths, aliases and imports over several lines |
| Source code is not scanned for credentials; secrets are checked only in test and example files | Keys of a known shape are flagged on added lines of every text file. General secret scanning stays with gitleaks and detect-secrets | Pasting a key into ordinary code is the same mistake as pasting it into a test |
| No MCP review tool, so that an agent can't tune its code against the checks | Agents see every finding through `review_staged_changes`, RIP-B1 and RIP-S4 included, and can edit until they stop. ADR-0025 added the tool without discussing this | **Accepted risk.** For these two checks the edit that stops the finding is usually the fix. It is not always: a key split over two strings also stops RIP-S4 |

The owner approved these changes with the design on 2026-12-22. Everything else in ADR-0023 stands: a staged secret file always blocks, accepted findings stay in the report, and the hook fails open.

**What was not built: used code in answers.**

The design had a fifth part: add the definitions that the shown code uses to what the chat model sees. It depended on an early test, with a rule set before the run: go on only if the graph shows at least 3 more expected files than the best other version, and loses at most 1. On 44 tuning questions that expect 87 files, today's context shows 47, more search results in the space left 53, and the graph 54. That is 1 more, not 3, so the part was dropped. The decision was close: other orders of adding the code would have passed, but they were not the version fixed before the run, and with the best order for each side both show 57. Nothing in chat changed, and ADR-0012 stands as it is. The numbers are in the [sprint report](../sprints/sprint-20.md#early-test-for-answers).

**Consequences:**

Positive, as measured (2026-12-31 unless a date is given; details in the [sprint report](../sprints/sprint-20.md#results)):

| What | Result | Needed |
|---|---|---|
| Listed uses that are real, against mypy and the TypeScript compiler | Python 99.99% of 16,901; TypeScript 99.94% of 3,177 | 95% |
| Python uses found: functions, classes | 100%, 100% | 95% |
| Python uses found: methods outside tests | public 97.72%, all 98.70% | 90% |
| TypeScript uses found: top-level names | 100% | 95% |
| `--impact` over the last 100 commits | 99 empty lists, 9 lines at most | 70 empty, 20 lines |
| RIP-S4 (2026-12-23) | every planted case found; 0 findings in 249 commits and in 119 external diffs | no false alarm in history, at most 1 in the diffs |
| RIP-B1 to B3 (2026-12-23) | 14 planted cases: 8 problems found, 6 clean ones silent | all found, no false alarm |
| RIP-G1 | every planted case found; 0 findings in 342 commits | no false alarm |
| Hook, nothing removed and no rules file | at most 16 ms more | 30 ms |
| Hook, otherwise, 20 files | at most 470 ms more, at full processor speed | 500 ms |
| `--impact`, whole command | 4.3 to 5.0 s in six runs, at full processor speed | 5 s |

Negative, and what the numbers do not show:

- **The graph finds less in other projects.** This repository states nearly all its types. In httpx, measured with an earlier version (2026-12-23), it found 86.2% of the uses of public methods, **under the 90% asked for here**, and in @tanstack/query-core 78% of the uses of all methods. Uses on objects whose type mypy or TypeScript does not know are in neither number: 888 in Python and 237 in TypeScript here. This frontend has almost no classes, so its numbers say nothing about methods.
- **`--impact` has little room under its limit.** Two hours before the last six runs, on nearly the same code, it took 4.5 to 5.1 s after a first run of 5.9 s. It reads every source file on each run, so its time grows with the repository. On battery, with other programs busy, it took 13 to 38 s. After 30 s it stops and says how many files it did not look at.
- **On a busy computer** the hook has gone over its 30 ms limit, with up to 48 ms more.
- **RIP-S4 was not measured on real keys.** Keys in the external diffs were masked before they were saved.
- **Committed history says little about `--impact` and RIP-G1,** because its authors had already fixed every place. With each changed file put alone on the version before it, over 300 commits, `--impact` listed 56 places in Python and 7 in TypeScript, and the real commit changed 55 and 7 of them. The TypeScript side rests on those 7 places.
- **The hook parses code now.** If a parser ends the whole process, the findings of that commit are lost and the commit goes through, except that a staged secret file still blocks.

**Known misses:**

*The graph, Python.* Not followed: an object whose type the code does not state, a union of two classes, a variable given two types, the parameter of a `lambda`, what a function of another package returns, `getattr`, and a second `import *` in an ordinary module. What Python calls by itself (`__enter__`, `__add__`, `__len__`) is no use. A class that fits a `Protocol` without inheriting it gets no uses through it. In a folder without `__init__.py`, `import redis` beside a `redis.py` means that file, even if the package is meant.

*The graph, TypeScript and JavaScript.* Not followed: members of an interface to the classes that implement it (0 of 151 such calls here), an object that a function returned without a stated type, `this` in an object, `module.exports`, `export =`, and what `require()` gives except in `import x = require("m")`. `vi.mock("m")` and `jest.mock("m")` are no uses. Code that the grammar can't read is skipped, and the file is named as read in part.

*The graph, both.* Uses never cross from one language to the other. A name built at run time is not found. Other languages are not covered.

*Import rules.* Not seen: a name passed on by an ordinary third file, a name built at run time, and `exec`. The review can't see an unchanged file that starts to break a rule because an `__init__.py`, an `index.ts` or a `tsconfig.json` changed; `rip boundaries` does. Imports of the repository's own packages by name, `#name`, `/path` and `rootDirs` are listed as not followed. A rule about files that RIP can't read, such as Go, holds without checking anything. A new folder is not covered by a rule that lists folders one by one.

*Keys.* Not found: a password, a key of another provider, a key split over two strings, an encrypted private key with a `Proc-Type:` line, a key right after a written `\n` inside a string, and a bare key alone on a line of a test data file. A value with a placeholder word in it is skipped. RIP's own check rules and their tests are left out by path.

*Removed but still imported (RIP-G1).* Left out: methods, `import * as x` followed by `x.name` in TypeScript while the file is still there, names in strings, and definitions that stand indented unless another removed line starts the check. If a file in between passes a name on under another one, only that file is reported. If more than 200 files say a removed name, the check reports that it did not run. Only the guards `except ImportError` and `except ModuleNotFoundError` are understood, so a place that is guarded in another way is reported although it works.

*Impact.* Not seen: a changed type alone or a changed return type, a decorator that changes what a function takes, a name in a string (pytest's `monkeypatch` strings are followed), a new field of a dataclass, `def` that became `async def`, changed props of a React component, imports that a changed alias breaks, and files that git does not track. A place that the same commit changed is counted and not checked. A call with `*values` or `**values` is listed although it may be right.

The full lists are in [Code Graph](../architecture/backend/graph.md#limits) and [Review](../architecture/backend/review.md).

**Alternatives Considered:**

| Approach | Why it was not chosen |
|----------|-----------------------|
| A hosted graph service (Graphify over MCP) | Ready now and covers more languages, but code would leave the machine, against ADR-0001 |
| mypy and the TypeScript compiler inside RIP | They find more calls, but need Node and the project's packages on every user's machine. They are used in development only, to measure the graph |
| Python only | Smaller, but the frontend stays invisible. The owner asked for both |
| Matching names without types or scopes | Without scopes it gave 672 wrong uses of 9,621 in the trial, and names alone found 43% of the method calls outside tests |
| Listing everything a change touches | It would have printed something for 126 of 146 past commits. A list nobody reads is no help |
| `--impact` in the hook | It takes seconds on every commit. RIP-G1 does the surest part there |
| A graph on disk | It can go stale. Saving what was read would make `--impact` faster, and is planned for after the pause ([roadmap](../roadmap/README.md)) |
