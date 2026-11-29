# Review Subsystem

> **Status:** Complete
> **Sprint Introduced:** Sprint 16
> **Last Updated:** Sprint 16
> **Reading Time:** 8 minutes
> **Audience:** Backend contributors and developers who run `rip review`
> **Prerequisites:** none
> **Related ADRs:** ADR-0023, ADR-0001
> **Related APIs:** none (command line only)
> **Next Reading:** [Indexing](indexing.md)

---

## Executive Summary

`rip review --staged` checks the changes you have staged in git for the weakenings AI coding tools tend to make: a secret carried into a test or an example file, a test switched off, assertions removed or made vacuous, an error silenced or swallowed, an expected value rewritten to match the output. It reads only the staged diff, uses patterns (no model, no network), and takes a few milliseconds for a typical commit. An optional git pre-commit hook runs the same checks.

The checks are a floor, not a guarantee. A determined rewrite, such as `assert len(x) >= 0` instead of `assert True`, gets past them, and judging whether a changed expectation is right needs a model-based review (planned for Sprint 18). "0 findings" never means "safe". General secret scanning is left to gitleaks and detect-secrets.

The code is in `backend/app/review/`; the command is `backend/app/cli.py`. Design: [AI Code Checks Before Commit](../../superpowers/specs/2026-11-29-ai-code-checks-design.md). Decisions: [ADR-0023](../../adr/adr-0023-ai-code-checks.md).

---

## Install and run

```bash
uv tool install --from . repository-intelligence-platform   # or: pipx install .
rip review --staged
```

This gives RIP its own environment and a `rip` command that works in any git repository, whether or not it is a RIP project. From a checkout, `python -m app.cli review --staged` (run from `backend/`) does the same. The `rip` command loads only the review code, never the index, models or web server. The internal packages kept their names (`app`, `eval`), so the MCP launch command is unchanged and `.mcp.json` users need no change.

| Command | Does |
|---------|------|
| `rip review --staged` | Checks the staged changes and prints the findings |
| `rip review --staged --block` | Exits 1 on any open finding, not only secret files |
| `rip review --staged --accept-reviewed` | With `--block`, does not block on findings accepted by a note in the commit |
| `rip review --staged --json` | Prints the report as JSON |
| `rip review --install-hook [--block]` | Installs the pre-commit hook |
| `rip review --uninstall-hook` | Removes the hook RIP installed |

Exit codes: `0` nothing blocks, `1` something blocks, `2` an error (the message says which, for example "not a git repository").

### What blocks

| Mode | Blocks the commit |
|------|-------------------|
| Default (warn) | Only a staged secret file (RIP-S3) |
| `--block` | Every open finding except informational ones (RIP-T4 and notes), and a finding accepted by a note in the same commit, unless `--accept-reviewed` is given |

---

## The checks

Which files each check looks at:

- **Test file:** `test_*.py`, `*_test.py`, any file under a `tests/` or `__tests__/` directory, or `*.test.*` / `*.spec.*`.
- **Example file:** `.env.example`, `.env.sample`, `.env.template`, `.env.dist`, `*.example`, `*.sample`, `*.template`, `*.dist`. Example files are not secret files, so RIP may read them.
- **Code file:** `.py`, `.js`, `.jsx`, `.ts`, `.tsx`, `.mjs`, `.cjs`. The T and E checks look only at code files. Every other changed file is counted as not checked in the summary, with its extension.
- **Generated files** (`.min.*`, a `dist/` or `build/` path segment, or any added line over 1,000 characters) are skipped by the code checks and listed as not checked under `(generated)`. The secret checks still see test and example files.
- RIP's own rules, measurement corpus and their tests (`backend/app/review/`, `backend/eval/review/`, `backend/tests/review/`) are excluded by path.

| ID | Check | Fires when | Blocks with `--block` |
|----|-------|-----------|----------------------|
| RIP-S1 | Test asserts a secret value | An added line in a test file holds a literal that has a credential shape, or equals a non-placeholder value in any example file tracked in the index (not only one changed in this diff) | yes |
| RIP-S2 | Example file holds a real-looking value | An added line in an example file, including a commented-out line, gives a secret-like name a non-placeholder value, or contains a credential-shaped literal | yes |
| RIP-S3 | Secret file staged | A staged path matches the secret-file rules (the same rules the workspace uses to refuse reading), or a rename or copy comes from such a path. Example files are excluded | always, in every mode; cannot be accepted |
| RIP-T1 | Test skipped or switched off | An added line in a code file adds an unconditional skip or expected failure (`pytest.mark.skip`, `pytest.skip(`, `xfail`, `unittest.skip`, `it.skip`, `test.skip`, `describe.skip`, `xit`, `xdescribe`, `it.todo`, `it.fails`, `.only` and similar). `skipif` and `skipIf` do not fire | yes |
| RIP-T2 | Assertions removed | In a test file, removed lines hold assertions and no added line in the same hunk does, or an assertion is commented out. One finding per hunk, with the count; deleting a whole test file is one finding per file | yes |
| RIP-T3 | Assertion that cannot fail | An added line in a code file asserts a constant (`assert True`, `assert 1`, `expect(true).toBe(true)` and close variants) | yes |
| RIP-T4 | Expected value changed | In a test file, a hunk removes an assertion and adds one with the same subject but a different expected value or a weaker comparison, in a commit that also changes non-test code. It asks a person to confirm the new expectation is right | never (informational) |
| RIP-E1 | Error check silenced, blanket form | An added line in a code file adds a suppression that names no rule: bare `# noqa`, `# type: ignore` without a code, `# pyright: ignore` without a rule, `eslint-disable` without a rule, `@ts-ignore`, `@ts-nocheck`. Specific forms such as `# noqa: SLF001` do not fire | yes |
| RIP-E2 | Error swallowed broadly | An added line in a code file starts a broad handler (bare `except:`, `except Exception`, `except BaseException`, or a JavaScript or TypeScript `catch`) whose body is empty or only `pass` / `...`, judged within the hunk | yes |

A finding also appears as **RIP-NOTE** (informational, never blocks) when an acceptance note is invalid, or when a valid note matches no finding.

### Definitions

- **Secret-like name:** contains `password`, `passwd`, `secret`, `token`, `api_key`, `apikey`, `private_key`, `access_key` or `credential`, in any case.
- **Credential shape:** `AKIA` + 16 characters; `ghp_`, `gho_` or `github_pat_`; `sk-` + 20 or more characters; `xox[abprs]-`; `-----BEGIN … PRIVATE KEY-----`; or a JWT (`eyJ…` with three dot-separated parts). Entropy alone is not a trigger: in this repository's history it fired on environment-variable names, API paths and model names.
- **Placeholder:** a value that is empty, made of one repeated character, wrapped as `<…>`, `${…}` or `{{…}}`, or that contains (case-insensitively) `changeme`, `change-me`, `change_me`, `example`, `dummy`, `fake`, `placeholder`, `your-`, `your_`, `xxx`, `***`, `replace` or `todo`. A value that is exactly `test` is a placeholder; `test` inside a longer value is not.

### Limits to know about

- **Comment-only handlers count as empty** (RIP-E2), whatever the comment style. A `pytest.skip(` inside an `if` or `except` still counts as RIP-T1. Deliberate cases take an acceptance note.
- **A commented `name: value` pair in an example file** needs a digit before it counts as a value. The `NAME=value` form does not.
- **A real value copied from `.env`** that has no credential shape and appears in no example file is not caught. Catching it would require reading `.env`.
- RIP-S1 and RIP-S2 were not measured on real tokens (see [Measuring the checks](#measuring-the-checks)).

---

## Accepting a finding

A developer accepts a finding with a note on the same added line or the added line directly above it, in the file's own comment syntax:

```python
# rip: accepted RIP-T1 — flaky on Windows, issue #42
```

- The note names the check ID and gives a reason of at least three words. A note with no reason or an unknown ID accepts nothing, and the review reports it as RIP-NOTE.
- A removed-line finding (RIP-T2) is accepted by a note on any added line in the same hunk.
- RIP-S3 cannot be accepted. RIP-T4 never blocks, so it needs no note.
- Notes count only in files the checks look at, so documentation that quotes the syntax produces no finding.
- **Acceptance is still reported.** Findings are raised on lines the commit adds, so a note is written in the same commit. Each such finding is listed under "Self-accepted in this commit" with its reason. In warn mode it does not block. With `--block` it still blocks unless a person passes `--accept-reviewed`.
- **The output never prints the acceptance syntax.** It says "see `rip review --help`", so the hook's own output does not teach an agent the way around it. The syntax is documented only here and in the `--help` text. Even a note's reason is checked: syntax text inside it is replaced before printing.

---

## Output

```
rip review --staged

RIP-S1  backend/tests/test_config.py:42    test holds the value "sk-p…" (51 chars) from example file .env.example
RIP-T1  frontend/src/api.test.ts:18        Test skipped (it.skip)

Self-accepted in this commit
RIP-E1  backend/app/llm/factory.py:77      blanket type: ignore — "third-party types are wrong, upstream PR 1234"

3 findings, 1 self-accepted. Checked 6 files, 214 changed lines in 0.08 s.
Not checked: 2 files (.go, .rs) — no rules for these languages.
These checks catch common forms only; see `rip review --help`.
```

The lines above are an illustration of the layout; the exact message wording is in `backend/app/review/`. What is fixed:

- **Masking.** Credential-shaped values are masked in every output, including a note's reason. A value of 16 characters or more shows its first four characters, `…` and its length; a shorter one shows only its length.
- **Line numbers.** Added lines cite the staged file. Removed lines cite the committed file and are marked "(removed)".
- **Not checked.** Files with no rules (other languages, binary files, generated files) are counted with their extension, so "0 findings" is never shown for files RIP did not look at.
- **Warn mode** says in its last lines that it only warned, because GUI git clients hide the output of a hook that succeeds.
- **`--json`** gives the same data: for each finding `check_id`, `path`, `line`, `side`, `message`, `informational`, `accepted`, `self_accepted`, `reason` and `blocks`, plus `checked_files`, `changed_lines`, `not_checked`, `notes`, `seconds`, `blocking_requested` and `exit_code`.

---

## Reading git safely

- **Subprocess only.** Git runs with an argument list, no shell, and `GIT_OPTIONAL_LOCKS=0`. The inherited environment is kept, including `GIT_INDEX_FILE`, which `git commit <path>` uses for its temporary index. Nothing in the repository or the index is modified.
- **Repository settings cannot run commands or change the output format.** Every call passes `-c core.fsmonitor=false` and `-c core.quotepath=off`, and the diff calls pass `--no-ext-diff`, `--no-textconv`, `--no-color`, `--src-prefix=a/` and `--dst-prefix=b/`.
- **Output is read as bytes** and decoded as UTF-8, replacing invalid bytes.
- **Two steps.** First `git diff --cached --name-status -z -M -C` lists staged paths without any content. Then `git diff --cached -M -C` requests content, with a `:(exclude,literal)` pathspec for every secret-like path (and the old path of a rename or copy from one). A staged `.env` is reported by name, and its content never enters RIP; a test proves it.
- **Example files** are read from the index with `git show :<path>`, only for example files, never for secret-like paths.
- **Binary files and submodules** are skipped and counted as not checked.

### What "never read" covers

The guarantee is by file name. RIP never requests a secret-like path's content. A secret moved into an ordinarily named file that git does not link to the secret path is read like any other file, never printed unmasked, and not flagged. That covers an untracked `.env` that was copied, and a rename below git's similarity threshold. Renames and copies that git detects (`-M -C`) are caught as RIP-S3. General secret scanning is left to gitleaks and detect-secrets.

---

## The pre-commit hook

```bash
rip review --install-hook          # warns
rip review --install-hook --block  # blocks, recommended for GUI git clients
rip review --uninstall-hook
```

- It is installed where git looks for hooks (`git rev-parse --git-path hooks`), which handles worktrees and `core.hooksPath`.
- The hook is a POSIX `sh` script, which git runs on every platform (Git for Windows bundles its own `sh`). It calls RIP's interpreter by the absolute path written in at install time, so it works from git's shell and from GUI clients that have no `PATH` set up. It runs `<python> -m app.cli review --staged` (with `--block` if installed that way).
- It never overwrites a hook it did not install: it refuses and prints the line to add to the existing hook. Uninstall removes only a hook carrying RIP's marker.
- **It fails open.** If RIP's interpreter is gone (uninstalled, moved, upgraded), the hook prints that RIP's check did not run and how to reinstall, then lets the commit through. This covers a missing interpreter only: a broken install that still has its interpreter can exit non-zero and stop a commit.
- A staged secret file blocks in both modes. No GUI git client was tested.

If you move RIP (reinstall the tool, recreate its environment), reinstall the hook so it points at the new interpreter.

---

## Measuring the checks

The planted cases, the external set and the history tooling live in `backend/eval/review/` and are excluded from the checks. Run from `backend/`:

```bash
uv run python -m eval.review --history-repo .. --limit 200
uv run python -m eval.review --external <dir>
```

Running the checks is offline. The external set was collected once, with the network, by `eval/review/collect_external.py`; each diff records its source URL and licence.

Results (2026-11-29, after the generated-file and help-text fixes):

| Set | Result |
|-----|--------|
| Planted cases | 50 cases, recall 1.000; 12 clean cases, 0 false alarms |
| This repository's history | 110 non-merge commits; 35 findings (RIP-E2 5, RIP-NOTE 3, RIP-S3 3, RIP-T1 10, RIP-T2 1, RIP-T4 13); 29 real and 6 false, so 0.055 false alarms per commit; median 0.0043 s, slowest 0.28 s per commit |
| External AI-written diffs | 119 pull-request diffs from 24 repositories (Apache-2.0, MIT, BSD-3-Clause); 22 findings (RIP-T1 3, RIP-T2 3, RIP-T4 16), all labelled real, so 0.000 false alarms per diff; median 0.0035 s, slowest 0.077 s |

The 3 RIP-NOTE findings in the history come from old commits of `cli.py`, whose help text has since moved under `backend/app/review/`. The history set measures against the first parent of each commit, so it includes commits made before the fixes.

What these numbers do not show:

- **RIP-S1 and RIP-S2 were not measured on real tokens.** Credential-shaped values in the external set were masked before saving, and this repository's history has none. Their noise on real code is unmeasured.
- **RIP-T4 precision is uninformative.** All 16 external RIP-T4 findings were labelled real under a lenient reading (an expectation changed beside non-test code), and several accepted repositories are small personal projects.
- **AI authorship of the external pull requests** is evidenced by search-query matches on attribution text (for example "Generated with Claude Code", "Co-Authored-By: Claude"), not by checking each pull request's trailer.
- The history numbers come from one repository whose owner also wrote the checks.

---

## Code layout

| Module | Role |
|--------|------|
| `app/cli.py` | The `rip` command and its arguments |
| `app/review/git.py` | Safe git subprocess calls, staged paths, hook folder |
| `app/review/diff.py` | Parses the diff into files, hunks and numbered lines |
| `app/review/paths.py` | Classifies a path as test, example, code, excluded or generated |
| `app/review/secrets.py` | RIP-S1, RIP-S2, RIP-S3 |
| `app/review/weakening.py` | RIP-T1 to RIP-T4, RIP-E1, RIP-E2 |
| `app/review/values.py` | Placeholders, credential shapes, masking |
| `app/review/acceptance.py` | Reads acceptance notes |
| `app/review/engine.py` | Runs the checks, applies notes, counts checked and unchecked files |
| `app/review/report.py` | Text and JSON output, with masking |
| `app/review/hook.py` | Installs and removes the hook |
| `app/review/help_text.py` | The `--help` epilog |

---

## Related Documents

| Document | Link |
|----------|------|
| Design | [AI Code Checks Before Commit](../../superpowers/specs/2026-11-29-ai-code-checks-design.md) |
| ADR | [ADR-0023](../../adr/adr-0023-ai-code-checks.md) |
| MCP server | [mcp-server.md](mcp-server.md) |
