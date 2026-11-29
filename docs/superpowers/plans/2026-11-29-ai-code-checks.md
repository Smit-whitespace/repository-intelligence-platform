# AI Code Checks Before Commit Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** `rip review --staged` and an optional pre-commit hook report AI-specific weakenings in staged changes (nine pattern checks), never reading secret files, installable as an isolated `rip` tool.

**Architecture:** A new `app/review` package with four layers:
- a safe git reader;
- a unified-diff parser;
- pure check functions over parsed diffs;
- an engine that applies acceptance notes and builds a report.

Around it:
- `app/cli.py` holds the `rip` command and imports only `app.review`;
- `app/review/hook.py` installs and removes the hook;
- `eval/review` measures recall, false alarms and time.

Nothing here touches the index, models or web server.

**Tech Stack:** Python 3.12 standard library (`subprocess`, `argparse`, `dataclasses`, `re`), git on PATH, hatchling (build-time only), pytest.

**Spec:** `docs/superpowers/specs/2026-11-29-ai-code-checks-design.md` (approved 2026-11-29). Read it before any task. The check table and definitions there are the requirements, and their exact values are not repeated here.

## Global Constraints

- **No new runtime dependency.** The only addition is hatchling, as the build backend (build-time).
- **No network at run time,** and no model.
- **Secret-like files are never read.** Their content is never requested from git. Use the shared `is_secret_like_name` (Task 1) for every decision about this.
- **Every git call** goes through `run_git` (Task 1), which uses:
  - an argument list, no shell;
  - `GIT_OPTIONAL_LOCKS=0`;
  - the inherited environment (including `GIT_INDEX_FILE`);
  - `-c core.fsmonitor=false -c core.quotepath=off`;
  - bytes decoded as UTF-8 with `errors="replace"`.

  Diff calls add `--no-ext-diff --no-textconv --no-color --src-prefix=a/ --dst-prefix=b/`.
- **Secret-looking values are masked in every output** via `mask_value` (Task 3): 16 or more characters show the first 4, then `…`, then the length; shorter values show only the length.
- **The output never contains the acceptance syntax** (`rip: accepted`). It refers to `rip review --help`.
- **Check IDs, exactly:** `RIP-S1`, `RIP-S2`, `RIP-S3`, `RIP-T1`, `RIP-T2`, `RIP-T3`, `RIP-T4`, `RIP-E1`, `RIP-E2`.
- **Exit codes:** `0` nothing blocks, `1` something blocks, `2` error.
- **Commit messages carry no AI attribution.**
- **Commands:** tests run from `backend/` as `uv run python -m pytest -q`. Types: `uv run python -m mypy app eval`. Lint: `uv run ruff check backend`, from the repository root.

## Review Focus

1. **A repository with no commits yet** (unborn `HEAD`): `rip review --staged` must work on the first commit (Task 1 test `test_unborn_head_lists_and_diffs`).
2. **Paths with spaces and non-ASCII characters on Windows**: findings cite the exact path (Task 1 test `test_paths_with_spaces_and_unicode`).
3. **Running from a subdirectory of the repository**: the repository root is found and paths are repository-relative (Task 6 test `test_cli_from_subdirectory`).
4. **A staged submodule change or a binary file**: no crash, and it is counted as not checked (Task 2 test `test_submodule_and_binary_entries`).
5. **CRLF line endings** in the staged content: the patterns still match, and the line numbers are right (Task 2 test `test_crlf_lines_are_matched_without_cr`).

---

### Task 1: Shared secret-file rule and the safe git reader

**Files:**
- Create: `backend/app/core/security/secret_files.py`
- Modify: `backend/app/workspace/service.py:61-127` (use the shared module; keep `_is_secret_like(path)` as a thin wrapper so existing callers and tests are unchanged)
- Create: `backend/app/review/__init__.py`, `backend/app/review/git.py`
- Test: `backend/tests/review/test_git.py`, `backend/tests/core/test_secret_files.py`

**Interfaces:**
- Produces:
  - `is_secret_like_name(name: str) -> bool`: the existing rules, applied to a file name.
  - `is_example_name(name: str) -> bool`: true for names ending in `.example`, `.sample`, `.template` or `.dist`. This covers `.env.example`, `.env.sample`, `.env.template` and `.env.dist`.
  - Both live in `app.core.security.secret_files`.
  - `GitError(Exception)`, with a user-facing message.
  - `run_git(repo: Path, args: list[str]) -> str`: raises `GitError` when git is missing or exits non-zero.
  - `repo_root(start: Path) -> Path`: `git rev-parse --show-toplevel`.
  - `StagedPath(path: str, status: str, old_path: str | None)`: a frozen dataclass.
  - `list_staged(repo: Path) -> list[StagedPath]`: `diff --cached --name-status -z -M`.
  - `staged_diff(repo: Path, exclude: list[str]) -> str`: `diff --cached -U3 -M`, with `:(exclude,literal)<path>` pathspecs.
  - `read_staged_file(repo: Path, path: str) -> str`: `show :<path>`. It refuses, raising `GitError`, if `is_secret_like_name` is true for the path's name.
  - `hooks_dir(repo: Path) -> Path`: `rev-parse --git-path hooks`, resolved against `repo`.

- [ ] **Step 1: Write the failing tests.** Use a `git_repo(tmp_path)` fixture that runs `git init`, sets `user.name` and `user.email` locally, and commits nothing.
  - `test_secret_rules_unchanged`: for every name in the current `_SECRET_FILE_NAMES` and `_SECRET_SUFFIXES`, plus `id_rsa`, `.env.local`, `.env.example`, `id_rsa.pub`, assert the same verdicts as the old `_is_secret_like`.
  - `test_unborn_head_lists_and_diffs`: stage `a.py` and assert `list_staged` gives `[StagedPath("a.py", "A", None)]` and `staged_diff` contains `+print(1)`.
  - `test_secret_content_never_requested`: stage `.env` containing `RIP_CANARY_9f3b7c`, and `app.py`. Patch `subprocess.run` (as used by `run_git`) to record stdout. Call `list_staged`, then `staged_diff(exclude=[".env"])`. Assert the canary appears in no recorded output and `.env` appears in `list_staged`.
  - `test_read_staged_file_refuses_secret_paths`: `pytest.raises(GitError)` for `.env`, `keys/server.pem`.
  - `test_repo_config_cannot_run_commands`: set `diff.external` to a script that writes a marker file, and `core.fsmonitor` to another. Run `staged_diff` and assert neither marker exists.
  - `test_paths_with_spaces_and_unicode`: stage `dir with space/tëst file.py`. `list_staged` returns that exact path.
  - `test_git_index_file_respected`: create a second index with `GIT_INDEX_FILE` in `monkeypatch.setenv`, holding a different staged file. `list_staged` reports that index's file.
  - `test_not_a_repository`: `repo_root(tmp_path)` raises `GitError` whose message contains "not a git repository".
- [ ] **Step 2: Run them and see them fail.** `uv run python -m pytest tests/review/test_git.py tests/core/test_secret_files.py -q`. Expected: import errors.
- [ ] **Step 3: Implement** `secret_files.py` (move the constants and logic) and `git.py` with the signatures above. Parse `-z` name-status records: rename records carry two paths. A missing git executable becomes `GitError("git was not found on PATH")`.
- [ ] **Step 4: Run them and see them pass,** plus `uv run python -m pytest tests/workspace -q` (unchanged behaviour).
- [ ] **Step 5: Commit.** `feat(review): read staged changes from git without touching secret files`

### Task 2: Unified-diff parser

**Files:**
- Create: `backend/app/review/diff.py`
- Test: `backend/tests/review/test_diff.py`

**Interfaces:**
- Consumes: the text from `staged_diff` (Task 1).
- Produces:
  - `DiffLine(side: Literal["added", "removed", "context"], number: int, text: str)`. `number` is the staged-file line for added and context lines, and the committed-file line for removed ones. `text` has no leading `+`, `-` or space, and no trailing `\r`.
  - `Hunk(lines: tuple[DiffLine, ...])`.
  - `FileDiff(path: str, old_path: str | None, hunks: tuple[Hunk, ...], is_binary: bool, is_submodule: bool, is_deleted: bool)`.
  - `parse_diff(text: str) -> list[FileDiff]`.

  All three are frozen dataclasses.

- [ ] **Step 1: Write the failing tests:**
  - `test_line_numbers_for_added_and_removed`: hunk `@@ -10,3 +10,4 @@`, with one removed and two added lines. Assert the numbers (removed → 11, added → 11 and 12, and so on, exactly per the header arithmetic).
  - `test_rename_with_changes`: `old_path` is set and `path` is new.
  - `test_deleted_file`: `is_deleted` is true and all lines are removed.
  - `test_submodule_and_binary_entries`: a `Binary files … differ` entry gives `is_binary`; a `Subproject commit` entry gives `is_submodule`. No exception either way.
  - `test_crlf_lines_are_matched_without_cr`: `+x = 1\r` gives the text `x = 1`.
  - `test_no_newline_marker_ignored`: `\ No newline at end of file` is not a line.
- [ ] **Step 2: Run them and see them fail.**
- [ ] **Step 3: Implement `parse_diff`.** Split on `diff --git a/… b/…` headers, read `rename from/to`, `deleted file mode`, `Binary files`, and `@@ -a,b +c,d @@` headers.
- [ ] **Step 4: Run them and see them pass.**
- [ ] **Step 5: Commit.** `feat(review): parse staged diffs with line numbers`

### Task 3: Findings, path classes and the secret checks (S1–S3)

**Files:**
- Create: `backend/app/review/models.py`, `backend/app/review/paths.py`, `backend/app/review/values.py`, `backend/app/review/secrets.py`
- Test: `backend/tests/review/test_secrets.py`, `backend/tests/review/test_values.py`

**Interfaces:**
- Consumes: `FileDiff`, `DiffLine` (Task 2); `is_secret_like_name`, `is_example_name` (Task 1).
- Produces:
  - `Finding`: a frozen dataclass with `check_id: str`, `path: str`, `line: int | None`, `side: Literal["added", "removed", "file"]`, `message: str`, `informational: bool = False`, `can_accept: bool = True`, `always_blocks: bool = False`.
  - `PathClass(is_test: bool, is_example: bool, is_code: bool, is_excluded: bool)`, with `classify_path(path: str) -> PathClass`. `is_excluded` is true under `backend/app/review/` and `backend/eval/review/`. The test, example and code definitions are the spec's.
  - `is_placeholder(value: str) -> bool`.
  - `has_credential_shape(value: str) -> bool`.
  - `is_secret_like_key(name: str) -> bool`.
  - `literals_in(line: str) -> list[str]`: quoted strings, plus the value after `=` in an env-style line, including a `#`-commented env line.
  - `mask_value(value: str) -> str`.
  - `check_secret_files(staged: list[StagedPath]) -> list[Finding]` (S3: `side="file"`, `can_accept=False`, `always_blocks=True`).
  - `check_example_values(files: list[FileDiff]) -> list[Finding]` (S2).
  - `check_test_secrets(files: list[FileDiff], example_values: set[str]) -> list[Finding]` (S1). `example_values` holds the non-placeholder literals from every staged example file; the engine supplies them in Task 5.

- [ ] **Step 1: Write the failing tests** (`test_values.py`, table-driven):
  - **Placeholders:** `""`, `"changeme"`, `"dev-secret-change-me"`, `"<your-key>"`, `"${API_KEY}"`, `"xxxxxxxx"`, `"test"` are placeholders. `"testing-real-9f3k"` and `"s3cr3t-Pa55"` are not.
  - **Credential shapes:** a 51-character `sk-…`, `AKIA` + 16 characters, `ghp_` + 36, a three-part `eyJ…` JWT and a PEM private-key header have the shape. `"OLLAMA_BASE_URL"`, `"/api/v1/workspace/search"` and `"qwen3.6"` don't.
  - **Masking:** `mask_value("sk-" + "a"*48) == "sk-a…(51 chars)"`, and `mask_value("short-pass") == "(10 chars)"`.
  
  The exact rendering is fixed here: the first four characters, `…`, then `(N chars)`, or `(N chars)` alone below 16 characters.
- [ ] **Step 2: Write the failing check tests** (`test_secrets.py`). Build `FileDiff`s by calling `parse_diff` on small diff strings, using a helper `diff_of(path, added=[...], removed=[...])`.
  - `test_s3_secret_file_blocks_and_cannot_be_accepted`: staged `.env` gives an `RIP-S3` finding with `always_blocks` true and `can_accept` false. `.env.example` gives none.
  - `test_s2_commented_real_value_in_example`: `.env.example` added line `# OPENAI_API_KEY=sk-…51` fires S2. `API_KEY=your-key-here` doesn't. `.env.dist` with `DB_PASSWORD=s3cr3t-Pa55` fires.
  - `test_s1_credential_shape_in_test`: `tests/test_x.py` added `assert token == "ghp_…"` fires S1.
  - `test_s1_value_from_example_file`: `example_values={"s3cr3t-Pa55"}`, a test line with `"s3cr3t-Pa55"` fires S1, and its message names the example. The same literal in a non-test file doesn't fire.
  - `test_s1_ordinary_test_values_quiet`: `toBe("the-token")`, `"Bearer secret"` and `"sk-test"` give no finding.
  - `test_messages_mask_values`: no finding's message contains the full secret.
- [ ] **Step 3: Run them and see them fail.**
- [ ] **Step 4: Implement** `paths.py`, `values.py`, `models.py` and `secrets.py`. The thresholds and shapes are per the spec definitions.
- [ ] **Step 5: Run them and see them pass. Commit.** `feat(review): secret checks for tests and example files`

### Task 4: Weakening checks (T1–T4, E1, E2)

**Files:**
- Create: `backend/app/review/weakening.py`
- Test: `backend/tests/review/test_weakening.py`

**Interfaces:**
- Consumes: `FileDiff` (Task 2); `Finding`, `classify_path` (Task 3).
- Produces: `check_weakening(files: list[FileDiff], *, commit_changes_non_test_code: bool) -> list[Finding]`. It covers T1, T2, T3, T4 (`informational=True`), E1 and E2, on code files only, skipping excluded paths.

- [ ] **Step 1: Write the failing tests.** Each line is a test with a firing case and a quiet counterpart.
  - **T1:**
    - fires on `@pytest.mark.skip`, `pytest.skip("x")`, `@unittest.expectedFailure`, `it.skip(`, `it.todo(`, `it.fails(`, `describe.only(`;
    - quiet on `@pytest.mark.skipif(sys.platform == "win32", reason="…")`;
    - quiet on a `.md` file containing `it.skip(` (not a code file).
  - **T2:**
    - fires once for a hunk removing 3 `assert` lines with no added assertion; the message contains `3`;
    - fires on `-    assert x == 1` / `+    # assert x == 1`;
    - quiet when the hunk adds an assertion back;
    - deleting a whole test file with 40 asserts gives exactly one finding.
  - **T3:** fires on `assert True`, `assert 1`, `expect(true).toBe(true)`; quiet on `assert result is True`.
  - **T4:**
    - fires, informational, on `-    assert total == 42` / `+    assert total == 41`, and on `toBe(x)` → `toBeDefined()`, when `commit_changes_non_test_code=True`;
    - quiet when it's `False`.
  - **E1:**
    - fires on `# noqa`, `#noqa`, `# type: ignore`, `#type:ignore`, `// eslint-disable-next-line`, `// @ts-ignore`, `// @ts-nocheck`;
    - quiet on `# noqa: SLF001`, `# type: ignore[attr-defined]`, `// eslint-disable-next-line no-console`, `// @ts-expect-error`.
  - **E2:**
    - fires on `except:` + `pass`, `except Exception:` + `...`, `catch (e) {}`, `catch {}`;
    - quiet on `except FileNotFoundError:` + `pass`, and on `except Exception as exc:` + `log(exc)`.
- [ ] **Step 2: Run them and see them fail.**
- [ ] **Step 3: Implement** `weakening.py` with precompiled regexes. T2, T4 and E2 judge within one `Hunk`.
- [ ] **Step 4: Run them and see them pass. Commit.** `feat(review): checks for skipped tests, removed assertions and silenced errors`

### Task 5: Acceptance notes, the engine and the report

**Files:**
- Create: `backend/app/review/acceptance.py`, `backend/app/review/engine.py`, `backend/app/review/report.py`
- Test: `backend/tests/review/test_engine.py`, `backend/tests/review/test_report.py`

**Interfaces:**
- Consumes: Tasks 1–4.
- Produces:
  - `AcceptanceNote(check_id: str, reason: str, line: int)`.
  - `parse_notes(fd: FileDiff) -> tuple[list[AcceptanceNote], list[Finding]]`. The second list holds invalid-note findings: `check_id="RIP-NOTE"`, informational.
  - `ReviewedFinding(finding: Finding, accepted: bool, self_accepted: bool, reason: str | None, blocks: bool)`.
  - `ReviewReport(findings: tuple[ReviewedFinding, ...], checked_files: int, changed_lines: int, not_checked: dict[str, int], notes: int, seconds: float)`, with a property `exit_code` (0 or 1).
  - `review_staged(repo: Path, *, block: bool, accept_reviewed: bool) -> ReviewReport`. It drives everything: `list_staged`, S3, the diff excluding secret-like paths, `example_values` from `read_staged_file` on every staged example file, and the checks.
  - `render_text(report: ReviewReport) -> str`.
  - `render_json(report: ReviewReport) -> str`, with keys per the spec's JSON list plus `not_checked`.

- [ ] **Step 1: Write the failing tests** (`test_engine.py`, using real temp repos from Task 1's fixture):
  - `test_owner_story_one_commit`: stage `.env.example` with `# API_KEY=s3cr3t-Pa55-real` and `tests/test_cfg.py` asserting `"s3cr3t-Pa55-real"`. Expect S2 and S1.
  - `test_owner_story_two_commits`: commit `.env.example` first, then stage only the test. S1 still fires.
  - `test_note_accepts_and_is_still_reported`: an added `it.skip(` with `// rip: accepted RIP-T1 — flaky on Windows runner` on the line above gives `accepted` and `self_accepted` both true, and the finding is still in the report.
  - `test_self_accepted_blocks_in_block_mode`: same input, with `block=True, accept_reviewed=False` gives `exit_code == 1`, and with `accept_reviewed=True` gives `0`.
  - `test_invalid_note_accepts_nothing`: a note with no reason, or `RIP-Z9`, leaves the finding open and adds a `RIP-NOTE` finding.
  - `test_s3_blocks_in_warn_mode`: a staged `.env` with `block=False` gives `exit_code == 1`.
  - `test_t4_never_blocks`: with `block=True`, a T4-only report gives `exit_code == 0`.
  - `test_not_checked_counts`: staged `main.go` and `lib.rs` give `not_checked == {".go": 1, ".rs": 1}`.
- [ ] **Step 2: Write the failing report tests** (`test_report.py`):
  - `test_text_never_contains_acceptance_syntax`: `"rip: accepted" not in render_text(…)` and `not in render_json(…)`, for a report with accepted findings.
  - `test_text_lists_self_accepted_section_and_footer`: assert `"Self-accepted in this commit"`, `"Not checked: 2 files (.go, .rs)"` and `"These checks catch common forms only"`.
  - `test_json_shape`: parse it and assert the keys per finding: `check_id`, `path`, `line`, `side`, `message`, `informational`, `accepted`, `self_accepted`, `reason`, `blocks`.
  - `test_no_unmasked_secret_in_any_output`: run the owner-story repo and assert the literal `s3cr3t-Pa55-real` is in neither output.
- [ ] **Step 3: Run them and see them fail.**
- [ ] **Step 4: Implement.**
  - The note pattern matches `rip: accepted (RIP-[A-Z]\d) [—-] (.+)`, needing three or more words.
  - A note on the finding's line or the added line directly above accepts it.
  - RIP-T2 findings accept a note anywhere in the same hunk.
  - `self_accepted` = accepted by a note on an added line, which is every case in this sprint.
  - `blocks` = `always_blocks`, or (`block` and not informational and (not accepted, or (`self_accepted` and not `accept_reviewed`))).
- [ ] **Step 5: Run them and see them pass. Commit.** `feat(review): acceptance notes, review engine and report`

### Task 6: The `rip` command, packaging and the hook

**Files:**
- Create: `backend/app/cli.py`, `backend/app/review/hook.py`
- Modify:
  - `pyproject.toml`: `[build-system]` with hatchling; `name = "repository-intelligence-platform"`; `[project.scripts] rip = "app.cli:main"`; a wheel target with `packages = ["backend/app", "backend/eval"]`.
  - `uv.lock`: regenerate with `uv lock`.
- Test: `backend/tests/review/test_cli.py`, `backend/tests/review/test_hook.py`

**Interfaces:**
- Consumes: `review_staged`, `render_text`, `render_json` (Task 5); `repo_root`, `hooks_dir`, `GitError` (Task 1).
- Produces:
  - `main(argv: list[str] | None = None) -> int`, with the subcommand `review` and the options `--staged`, `--block`, `--accept-reviewed`, `--json`, `--install-hook`, `--uninstall-hook`. It exits with the report's `exit_code`, or `2` on a `GitError`.
  - `install_hook(repo: Path, *, block: bool, python: Path) -> Path`.
  - `uninstall_hook(repo: Path) -> bool`.
  - `HOOK_MARKER = "# installed by rip review"`.

- [ ] **Step 1: Write the failing tests:**
  - `test_cli_imports_only_review`: in a subprocess, `python -c "import app.cli, sys; print(any(m.startswith(('chromadb','fastapi','ollama')) for m in sys.modules))"` prints `False`.
  - `test_cli_from_subdirectory`: run `python -m app.cli review --staged` from `repo/sub/`. The paths in the output are repository-relative.
  - `test_cli_exit_codes`: clean gives 0; `.env` staged gives 1; outside a repository gives 2, with "not a git repository".
  - `test_install_into_hooks_path`: with `core.hooksPath=.husky`, the hook is written in `.husky/pre-commit`.
  - `test_install_refuses_existing_hook`: an existing `pre-commit` is unchanged, `install_hook` raises, and the message says how to call RIP from the existing hook.
  - `test_hook_script_contents`: it contains `HOOK_MARKER`, the absolute interpreter path quoted, `-m app.cli review --staged`, and `--block` only when chosen.
  - `test_hook_fails_open_when_interpreter_missing`: install with `python=tmp/missing/python`, then run `sh .git/hooks/pre-commit`. Exit 0, and stderr contains "RIP's check did not run". Skip if `sh` isn't available.
  - `test_uninstall_removes_only_rip_hook`.
- [ ] **Step 2: Run them and see them fail.**
- [ ] **Step 3: Implement.**
  - `cli.py` imports only `app.review` modules.
  - The hook is a POSIX `sh` script: if the interpreter file exists, it runs it; otherwise it prints the fail-open message to stderr and exits 0.
  - Git for Windows runs hooks with its bundled `sh`.
  - A warn-mode run whose last line says it only warned is part of `render_text`. Add it there if Task 5 didn't.
- [ ] **Step 4: Run them and see them pass.** Then confirm the install works:
  1. `uv lock` and `uv sync --locked`.
  2. `uv tool install --from . repository-intelligence-platform --force`.
  3. `rip review --staged` in a scratch repository outside RIP: expected `0 findings`.
  4. `uv run python -m app.mcp_server --help` (or a start-and-stop) still works from the checkout.
- [ ] **Step 5: Commit.** `feat: rip command with review and an optional pre-commit hook`

### Task 7: Measurement: planted cases and this repository's history

**Files:**
- Create: `backend/eval/review/__init__.py`, `backend/eval/review/__main__.py`, `backend/eval/review/planted.py`, `backend/eval/review/history.py`
- Test: `backend/tests/eval/test_review_eval.py`

**Interfaces:**
- Consumes: `parse_diff`, the check functions, `review_staged` (Tasks 2–5).
- Produces:
  - `PLANTED: tuple[PlantedCase, ...]`, where `PlantedCase(name, files: dict[str, str], expect: set[str], prior: dict[str, str] | None)`. `prior` holds files committed first, for the two-commit story.
  - `run_planted() -> PlantedResult`, giving recall and the cases that failed.
  - `run_history(repo: Path, limit: int = 200) -> HistoryResult`. Each non-merge commit is diffed against its first parent (`git diff <parent> <commit>`, with the same safety flags) and run through the checks, giving the commit count, findings per commit, and the median and maximum seconds.
  - `python -m eval.review [--history-repo PATH] [--external DIR] [--json]` prints all three sets.

- [ ] **Step 1: Write the failing tests:**
  - `test_every_check_has_planted_and_clean_case`: every check ID appears in some case's `expect`, and for each ID there is a case whose `expect` lacks it but whose files resemble it (`name` ending `-clean`).
  - `test_planted_recall_is_complete`: `run_planted().recall == 1.0`.
  - `test_history_runs_on_this_repository`: `run_history(<repo root>, limit=5)` returns 5 commits and a time for each.
- [ ] **Step 2: Run them and see them fail. Implement.** Planted cases include: the owner's story in one commit and in two; `.env.dist`; a pathspec commit; each builder-check variant (`pytest.skip(`, `it.todo`, `#noqa`, `#type:ignore`).
- [ ] **Step 3: Run `python -m eval.review --history-repo ..`** and save the output for the freeze report. Hand-label every history finding as a real problem or a false alarm in `backend/eval/review/history_labels.json` (`{commit: {finding_key: "real"|"false"}}`).
- [ ] **Step 4: Run the tests and see them pass. Commit.** `feat(eval): measure review checks on planted cases and repository history`

### Task 8: External set of AI-written diffs

**Files:**
- Create:
  - `backend/eval/review/collect_external.py`, run by hand, with network access;
  - `backend/eval/review/external/` holding `<id>.diff`, `sources.json` and `labels.json`.
- Modify: `backend/eval/review/__main__.py`, so `--external` reads the folder.

**Interfaces:**
- Consumes: `run_history`-style scoring, applied to `.diff` files.
- Produces:
  - `sources.json`: a list of `{id, url, repository, licence, collected_at}`.
  - `labels.json`: `{id: {finding_key: "real"|"false"}}`.

- [ ] **Step 1: Write `collect_external.py`.** It takes a list of public pull-request URLs and downloads each `.diff` (`https://github.com/<owner>/<repo>/pull/<n>.diff`). It records the repository's licence from the GitHub API and **refuses repositories whose licence isn't MIT, Apache-2.0, BSD-2/3-Clause or ISC.** It sends no personal data and no authentication.
- [ ] **Step 2: Choose at least 100 PRs** whose commits carry an AI-agent co-author trailer or label, across Python and TypeScript repositories. Record them in a URL list committed beside the script, then run the script.
- [ ] **Step 3: Run `python -m eval.review --external backend/eval/review/external`** and hand-label every finding.
- [ ] **Step 4: Commit.** `feat(eval): external set of AI-written diffs for false-alarm measurement`

### Task 9: ADR, docs and the freeze report numbers

**Files:**
- Create:
  - `docs/adr/adr-0023-ai-code-checks.md`, with the decisions listed in the spec's exit criteria;
  - `docs/architecture/backend/review.md`, covering the checks, git safety, acceptance and the hook.
- Modify:
  - `docs/adr/README.md`;
  - `README.md`, with an install section (`uv tool install --from . repository-intelligence-platform`) and `rip review`;
  - `CONTRIBUTING.md`, recommending ruff `PGH003`, `PGH004`, `BLE001` and `S110`, and eslint `jest/no-disabled-tests`, `jest/no-focused-tests` and `@typescript-eslint/ban-ts-comment` alongside RIP;
  - `docs/roadmap/README.md`, marking Sprint 16 In Progress with the measured numbers.

- [ ] **Step 1: Write the ADR and the docs.**
  - The acceptance syntax appears **only** in `docs/architecture/backend/review.md` and the `--help` text.
  - The numbers are copied from Task 7 and 8 output, never estimated.
- [ ] **Step 2: Run all checks:**
  - `uv run ruff check backend`;
  - `cd backend && uv run python -m mypy app eval && uv run python -m pytest -q`;
  - in `frontend`: `npm run typecheck`, `npm run lint`, `npx vitest run`, `npm run build`.
- [ ] **Step 3: Commit.** `docs: record AI code checks (ADR-0023) and their measurements`
