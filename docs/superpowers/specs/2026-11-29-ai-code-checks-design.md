# Sprint 16 — AI Code Checks Before Commit: Design

> **Status:** Approved (2026-11-29), revised after a builder check and an adversarial challenge
> **Date:** 2026-11-29
> **Sprint:** 16
> **Direction:** [RIP Direction](2026-11-28-rip-direction-design.md) (approved 2026-11-29)

## Intent

AI coding tools write code fast and then defend it. Two habits get past a developer who trusts the tool:

- **Carrying secrets into code.** The owner's example: an AI copied a real secret from `.env` into an `.env.example` comment, then wrote a test asserting that exact value.
- **Making it pass instead of making it work.** Skipping a test, deleting an assertion, writing an assertion that cannot fail, silencing a type error, swallowing an exception, or rewriting an expected value to match the output.

Sprint 16 gives the developer a **neutral check of their staged changes before they commit**. It is fast enough for every commit, never reads secret files, and makes every finding visible with its file and line. It is also the sprint that makes RIP **installable** as a `rip` command that works in any git repository. It is the first part of RIP's review; a model-based review follows in Sprint 18.

### What RIP adds over linters and scanners

Several checks below resemble existing linter rules:

- ruff: `PGH003`, `PGH004`, `BLE001`, `S110`, and the pytest rules;
- eslint: `jest/no-disabled-tests`, `jest/no-focused-tests`, `@typescript-eslint/ban-ts-comment`.

Linters judge whole files. RIP judges **what this commit changed**, and only for changes that make the code **weaker**: a test switched off, an assertion removed or loosened, a check silenced, a secret carried into a test or an example. It also reports how each weakening was accepted.

The docs recommend turning those linter rules on alongside RIP. RIP does not replace them.

### What it does not promise

The checks are a **floor, not a guarantee**:

- Patterns catch the common, literal forms. A determined rewrite, such as `assert len(x) >= 0` instead of `assert True`, gets past them.
- Judging whether a changed expectation is right needs the model-based review in Sprint 18.

The output and docs say this plainly, so "0 findings" is never read as "safe".

## Goals

- `rip review --staged` reports AI-specific weakenings in the staged diff, each with check ID, file, line and a short reason, in well under a second for typical commits, in any git repository on the machine.
- An optional git pre-commit hook runs the same checks. It warns by default, blocks if the developer chose that at install time, and **always blocks a staged secret file**.
- An intentional finding can be accepted with an inline note and a reason. Acceptance is visible, and **a finding the same commit accepts for itself is labelled as such**.
- Ordinary commits stay quiet, measured on this repository and on an external set of real AI-written diffs.

## Non-goals

- **General secret scanning.** That's gitleaks' and detect-secrets' job. RIP doesn't look for credentials in ordinary source code, only where AI tools carry them: tests and example files.
- **Reading secret files.** `.env`, keys and credentials are never opened, and their content is never requested from git.
- **A model,** or any network access at run time.
- **Parsing code structure.** Checks are patterns on diff lines (owner's decision).
- **An MCP review tool.** If the authoring agent could check its own work against these rules, it would learn to rewrite until nothing fires. That is the opposite of a neutral review.
- **An app view.** Moved to a later sprint, so this one stays the checks, the command line and the hook.
- **Renaming RIP's internal packages.** Installing as an isolated tool makes it unnecessary (see Delivery).
- **Reviewing commits already made, or pull requests.**

## Anti-goals (failure even if it "works")

- A hook slow enough that developers skip it with `--no-verify`.
- So many false alarms that findings are ignored. Deliberate, specific suppressions such as `# noqa: SLF001` must not fire.
- A way to silence a finding that hides it, or output that teaches the author how to silence it.
- Output that re-leaks a secret.
- Changing the developer's repository or git state, apart from the hook file they asked to install.
- A repository's own git configuration making RIP run commands.
- "0 findings" shown for files RIP didn't check at all.
- A broken RIP install stopping every commit.

## Decisions made by the owner

| Decision | Choice |
|---|---|
| What RIP checks | AI-specific problems only; general secret scanning is left to existing scanners |
| Scope | Both groups: secrets carried by AI-written code, and "making it pass" |
| Intentional findings | An inline note with a reason, still reported |
| How checks work | Patterns on the staged diff lines, no code parsing |
| Delivery | A real `rip` command that works in any repository |
| A staged secret file | Always blocks the commit, even in warn mode |
| Adversarial challenge (2026-11-29) | All nine changes applied: self-acceptance labelled and not taught; no MCP tool; an assertion-changed check; framing against linters; isolated install, no rename, no app view; an external measurement set; unchecked files reported; example files read in full; the smaller holes |

## Which files each check looks at

- **Test file:** `test_*.py`, `*_test.py`, any file under a `tests/` or `__tests__/` directory, or `*.test.*` / `*.spec.*`.
- **Example file:** `.env.example`, `.env.sample`, `.env.template`, `.env.dist`, `*.example`, `*.sample`, `*.template`, `*.dist`. Example files are not secret files, so RIP may read them.
- **Code file:** `.py`, `.js`, `.jsx`, `.ts`, `.tsx`, `.mjs`, `.cjs`. The T and E checks look only at code files. Every other changed file is counted as **not checked** in the summary, with its extension.
- **RIP's own rules and measurement corpus** are excluded by path.

## The checks

| ID | Check | Fires when | Blocks in `--block` mode |
|---|---|---|---|
| **RIP-S1** | Test asserts a secret value | An added line in a test file holds a literal that **(a)** has a credential shape, or **(b)** equals a non-placeholder value in **any staged example file**, read from the index (`git show :<path>`), not only one changed in this diff. Case (b) is the owner's story, caught even when the example and the test land in different commits | yes |
| **RIP-S2** | Example file holds a real-looking value | An added line in an example file, **including a commented-out line**, gives a secret-like name a non-placeholder value, or contains a literal with a credential shape | yes |
| **RIP-S3** | Secret file staged | A staged path matches RIP's secret-file rules (`backend/app/workspace/service.py:61-127`), excluding example files | **always, in every mode; can't be accepted** |
| **RIP-T1** | Test skipped or switched off | An added line in a code file adds an **unconditional** skip or expected failure: `pytest.mark.skip`, `pytest.skip(`, `xfail`, `unittest.skip`, `@unittest.expectedFailure`, `it.skip`, `test.skip`, `describe.skip`, `xit`, `xdescribe`, `it.todo`, `test.todo`, `it.fails`, or `.only`. Conditional skips (`skipif`, `skipIf`) don't fire | yes |
| **RIP-T2** | Assertions removed | In a test file, removed lines hold assertions (`assert`, `expect(`, `self.assert*`, `pytest.raises`) and no added line in the same hunk does, or an assertion is commented out. **One finding per hunk**, giving the count; deleting a whole test file is one finding per file | yes |
| **RIP-T3** | Assertion that cannot fail | An added line in a code file asserts a constant: `assert True`, `assert 1`, `expect(true).toBe(true)`, `expect(1).toBe(1)` and close variants | yes |
| **RIP-T4** | Expected value changed | In a test file, a hunk removes an assertion and adds one with the same subject but a different expected value or a weaker comparison (`==` → `is not None`, `toBe(x)` → `toBeDefined()`), **in a commit that also changes non-test code**. **Informational:** it asks a person to confirm the new expectation is right | **never** |
| **RIP-E1** | Error check silenced, blanket form | An added line in a code file adds a suppression **that names no rule**: bare `# noqa`, `# type: ignore` without `[code]`, `# pyright: ignore` without `[rule]`, `eslint-disable` without a rule, `@ts-ignore`, `@ts-nocheck`. Specific forms don't fire. Spacing variants such as `#noqa` and `#type:ignore` are matched | yes |
| **RIP-E2** | Error swallowed broadly | An added line in a code file starts a **broad** handler whose body is empty or only `pass` / `...`: bare `except:`, `except Exception`, `except BaseException`, or an empty JavaScript or TypeScript `catch`, judged within the hunk | yes |

**Definitions:**

- **Secret-like name:** contains `password`, `passwd`, `secret`, `token`, `api_key`, `apikey`, `private_key`, `access_key` or `credential`, in any case.
- **Credential shape:**
  - `AKIA` + 16 characters;
  - `ghp_`, `gho_` or `github_pat_`;
  - `sk-` + 20 or more characters;
  - `xox[abprs]-`;
  - `-----BEGIN … PRIVATE KEY-----`;
  - a JWT (`eyJ…` with three dot-separated parts).
  
  Entropy alone is not a trigger: in this repository's history it fired on environment-variable names, API paths and model names.
- **Placeholder:** a value is a placeholder if it is empty, made of one repeated character, wrapped as `<…>`, `${…}` or `{{…}}`, or **contains**, case-insensitively, one of: `changeme`, `change-me`, `change_me`, `example`, `dummy`, `fake`, `placeholder`, `your-`, `your_`, `xxx`, `***`, `replace`, `todo`. So `dev-secret-change-me` is a placeholder. A value that is exactly `test` is a placeholder, but `test` inside a longer value doesn't make it one.

**Accepted limit:** a real value copied from `.env` that has no credential shape and appears in no example file isn't caught. Catching it would require reading `.env`, which the owner ruled out.

## Accepting a finding

A developer accepts a finding with a note **on the same added line or the added line directly above**, in the file's comment syntax:

```
# rip: accepted RIP-T1 — flaky on Windows, issue #42
```

- The note names the check ID and gives a reason of at least three words. An invalid note, with no reason or an unknown ID, accepts nothing, and the review says why.
- **Removed lines (RIP-T2)** are accepted by a note on any added line in the same hunk.
- **RIP-S3 can't be accepted.** RIP-T4 never blocks, so it needs no note, but it can carry one.
- **Self-acceptance is labelled.** Findings are raised on lines this commit adds, so a note on them is written in the same commit. Each such finding is listed under **"Self-accepted in this commit"** with its reason.
  - In warn mode it doesn't block.
  - In `--block` mode it **still blocks**, unless a person runs `rip review --staged --accept-reviewed` or commits with `RIP_ACCEPT_REVIEWED=1` set. The env var exists for people's workflows. It is visible in the shell history, and documented as the human override.

  An agent can still set it. No local mechanism can tell a person from an agent, so the design relies on the override being explicit, visible and documented, never suggested in the output.
- **The output never prints the acceptance syntax.** It says "see `rip review --help` to accept a finding", and the syntax lives only in the docs. This keeps the hook's own output from teaching an agent the way around it.

## Output

```
rip review --staged

RIP-S1  backend/tests/test_config.py:42    Test asserts a value also in .env.example ("sk-p…", 51 chars)
RIP-T1  frontend/src/api.test.ts:18        Test skipped (it.skip)
RIP-T4  backend/tests/test_totals.py:31    Expected value changed with code (== 42 → == 41): confirm it is right

Self-accepted in this commit
RIP-E1  backend/app/llm/factory.py:77      blanket type: ignore — "third-party types are wrong, upstream PR 1234"

3 findings (1 informational), 1 self-accepted. Checked 6 files, 214 changed lines in 0.08 s.
Not checked: 2 files (.go, .rs) — no rules for these languages.
These checks catch common forms only; see `rip review --help`.
```

- **Masking:** secret-looking values are always masked in every output.
  - Values of 16 characters or more show their first four characters, `…`, and the length.
  - Shorter values show only the length.
- **Line numbers:**
  - added lines cite the staged file;
  - removed lines cite the committed file, marked "(removed)".
- **`--json`** gives the same data, with `check_id`, `path`, `line`, `side`, `message`, `informational`, `accepted`, `self_accepted`, `reason` and `blocks`, plus the not-checked files.
- **Exit codes:**
  - `0`: nothing blocks.
  - `1`: something blocks. A staged secret file always does. With `--block`, any open finding does, and so does a self-accepted one without `--accept-reviewed`.
  - `2`: an error, with a message saying which.

## Reading git safely

- **Subprocess only.** Git runs as a subprocess with an argument list, no shell, and `GIT_OPTIONAL_LOCKS=0`. The inherited environment is kept, including `GIT_INDEX_FILE`, which `git commit <path>` uses for its temporary index. Nothing in the repository or the index is modified.
- **Repository settings can't run commands or change the output format.** Every call passes:
  - `--no-ext-diff`, `--no-textconv`, `-c core.fsmonitor=false`;
  - `--no-color`, `--src-prefix=a/`, `--dst-prefix=b/`;
  - `-c core.quotepath=off`.
- **Output is read as bytes** and decoded as UTF-8, replacing invalid bytes.
- **Two steps:**
  1. List staged paths with `git diff --cached --name-status -z`.
  2. Request content with `git diff --cached`, using `:(exclude)` pathspecs for every secret-like path.

  A staged `.env` is reported by name, and its content never enters RIP; a test proves it.
- **Example files** are read from the index with `git show :<path>`. Example files only, never secret-like paths.
- **Binary files** are skipped and counted as not checked.

## Delivery

- **Installation as an isolated tool:**
  - `uv tool install` from the repository, or `pipx install`, gives RIP its own environment with the `rip` command on the PATH.
  - The project gains a build system (hatchling or similar, build-time only, approved by the owner) and a `rip` console command.
  - The distribution is renamed from `local-openclaw` to `repository-intelligence-platform`.
  - The internal packages (`app`, `eval`) **keep their names**: in an isolated environment they can't clash with anything. Running from a checkout keeps working as today.
- **Command:**
  - `rip review --staged [--block] [--accept-reviewed] [--json]`;
  - `rip review --install-hook [--block]`;
  - `rip review --uninstall-hook`.

  It loads only the review code, never the index, models or web server.
- **Hook:**
  - It is installed where git looks for hooks (`git rev-parse --git-path hooks`), which handles worktrees and `core.hooksPath`.
  - The hook script calls RIP's interpreter **by absolute path, written in at install time**, so it works from Git's own shell and GUI clients on Windows.
  - It never overwrites an existing hook: it refuses and prints how to call RIP from the existing one. Uninstall removes only RIP's own hook.
  - **It fails open.** If RIP's interpreter is gone (uninstalled, moved, upgraded), the hook prints a loud message saying RIP's check did not run and how to reinstall the hook, then lets the commit through. A broken tool must not stop every commit.
  - GUI clients hide output from successful hooks. So a warn-mode run says in its last line that it only warned, and the install message recommends `--block` for GUI users.

## Measurement

Two sets, both kept in the repository under `backend/eval/review/` and excluded from the checks:

- **Planted cases.** Diffs with one known problem each, at least one per check, each with a clean counterpart that must not fire. They include:
  - the owner's story in one commit;
  - the owner's story split across two commits;
  - the `.env.dist` variant;
  - a pathspec commit (`git commit <path>`).
- **External AI-written diffs.** A fixed set of at least 100 real pull-request diffs written with AI coding agents, from permissively licensed public repositories. Each records its source URL and licence.
  - It is collected once, with the network, by a documented script. Running the checks stays offline.
  - Findings are labelled once by hand.
  - This is the set that says how noisy RIP is on **other people's code**.
- **This repository's history.** Every non-merge commit up to the last 200 (90 today), diffed against its first parent, with the number used reported.

**Reported for each set:**
- recall, on the planted cases;
- false alarms per diff, on the external set and the history;
- time per commit: median and slowest.

A command reproduces them all offline.

## Exit criteria

- **All nine checks are implemented** (S1–S3, T1–T4, E1–E2), each with a planted problem and a clean counterpart, including the builder-check variants.
- **The numbers are in the freeze report:**
  - recall;
  - false alarms per diff on both the external set and this repository;
  - time per commit, with a median under 1 s.
- **Secrets stay protected:** a staged secret file's content is never requested from git (tested), and no secret-looking value appears unmasked in any output (tested).
- **The output never contains the acceptance syntax** (tested). Self-accepted findings are labelled, and block in `--block` mode without `--accept-reviewed` (tested).
- **The hook:**
  - installs into the right folder;
  - runs from Git's shell on Windows;
  - warns, blocks when asked, and always blocks on RIP-S3;
  - fails open with a message when RIP is missing;
  - refuses to overwrite an existing hook.
- **It installs and runs anywhere:** after `uv tool install`, `rip review --staged` works in a git repository that isn't a RIP project, and running from a checkout still works.
- **An ADR records the decisions:**
  - AI-specific checks only, and what RIP adds over linters;
  - patterns on diff lines;
  - acceptance that is still reported, and self-acceptance labelled;
  - secret files never read;
  - RIP-S3 always blocks;
  - no MCP review tool;
  - the hook fails open.
- **CI passes** on the backend and frontend.

## Constraints

- No new runtime dependency. The build backend is build-time only (approved).
- Offline at run time. Collecting the external set uses the network once, by a script, and its output is committed.
- Existing rules: no model writes files; secret-like files are never read.

## Left to the builder

- The module layout under `backend/app/` and the internal data types.
- The exact patterns, within the definitions above, tuned against the corpus.
- How the hunk-level judgements for RIP-T2, RIP-T4 and RIP-E2 work.
- Which public repositories and PRs make up the external set, within the licence rule.
- Whether to also ship a `.pre-commit-hooks.yaml` entry for the pre-commit framework.

## Moved to later sprints

- The app's review view, with its read-only API for registered projects.
- Any MCP access to review, which must be designed so the authoring agent can't use it to tune its code against the checks.
