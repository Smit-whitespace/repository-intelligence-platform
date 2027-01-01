# ADR-0023: AI Code Checks Before Commit

> **Amended by [ADR-0026](adr-0026-code-graph.md):** the commit checks now parse code for the import rules and for removed names, keys of a known shape are flagged in every text file, and agents see all findings through the MCP tool that [ADR-0025](adr-0025-model-review.md) added. The text below is the decision of Sprint 16.

**Status:** Adopted

**Context:**

AI coding tools write code fast and then defend it. Two habits get past a developer who trusts the tool: carrying a real secret into a test or an example file, and making a test pass instead of making the code work (a test skipped, an assertion removed or loosened, an error silenced or swallowed, an expected value rewritten to match the output). Sprint 16 adds `rip review --staged` and an optional git pre-commit hook that check the staged changes before they are committed. Design: [AI Code Checks Before Commit](../superpowers/specs/2026-11-29-ai-code-checks-design.md). How it works: [Review](../architecture/backend/review.md).

Constraints from earlier decisions: RIP is offline-first (ADR-0001), and secret-like files are never read (the rule the workspace already follows). A model-based review is planned for Sprint 18; this sprint is deterministic.

**Decision:**

- **AI-specific checks only.** RIP looks for the weakenings above. It does not scan source code for credentials in general; that stays with gitleaks and detect-secrets. Secrets are checked only where AI tools carry them: test files and example files.
- **What RIP adds over linters.** Several checks resemble linter rules (ruff `PGH003`, `PGH004`, `BLE001`, `S110`; eslint `jest/no-disabled-tests`, `jest/no-focused-tests`, `@typescript-eslint/ban-ts-comment`). Linters judge whole files. RIP judges what this commit changed, and only changes that make the code weaker. It also reports how each weakening was accepted. RIP does not replace those rules; [CONTRIBUTING](../../CONTRIBUTING.md) recommends turning them on alongside it.
- **Patterns on diff lines.** The checks are regular expressions and small hunk-level rules over the added and removed lines. No code is parsed and no model runs. This keeps a check well under a second, so it can run on every commit. The price is that only common, literal forms are caught: `assert len(x) >= 0` instead of `assert True` gets past RIP-T3.
- **Acceptance is still reported, and self-acceptance is labelled.** A developer can accept a finding with an inline note and a reason (the syntax is in `rip review --help` and [Review](../architecture/backend/review.md#accepting-a-finding)). The finding stays in the report. Findings are raised on lines the commit adds, so a note is written in the same commit; each such finding is listed under "Self-accepted in this commit" with its reason. In `--block` mode a self-accepted finding still blocks unless a person passes `--accept-reviewed`, or sets `RIP_ACCEPT_REVIEWED=1` for a commit made through the hook or a GUI client. An agent can set that variable too; no local mechanism tells a person from an agent, so the override is explicit, documented, and never suggested by the output. The output never prints the acceptance syntax, so the hook does not teach an agent the way around it.
- **Secret files are never read.** A staged path that looks like a secret file (`.env`, keys, credentials) is listed by name, and its content is never requested from git: it is excluded from the content diff by pathspec, and a test proves it. The guarantee is by file name (see Consequences).
- **RIP-S3 always blocks.** A staged secret file blocks the commit in every mode and cannot be accepted. A blocked commit costs one command to fix; a committed secret cannot be taken back.
- **No MCP review tool.** If the authoring agent could run the checks on its own work through MCP, it would learn to rewrite until nothing fires, which is the opposite of a neutral review. Any MCP access to review must be designed, in a later sprint, so the agent cannot tune its code against the checks.
- **The hook fails open.** The hook script calls RIP's interpreter by the absolute path written in at install time. Exit codes 0 (nothing blocks) and 1 (something blocks) pass through. If the interpreter is missing (uninstalled, moved, upgraded), or RIP exits with any other code, the hook says loudly that RIP's check did not run, gives the exit status and how to reinstall, then lets the commit through, in warn and block mode alike. RIP itself turns every error, including an import failure and an unexpected exception, into exit code 2 with a one-line message that never quotes file content. The hook's launcher imports RIP itself and exits 3 if RIP's package cannot be imported (a half-removed install), so that state fails open too instead of looking like a finding. A broken tool must not stop every commit. The hook never overwrites a hook it did not install.
- **An isolated install instead of a package rename.** `uv tool install --from . repository-intelligence-platform` (or `pipx`) gives RIP its own environment and a `rip` command. The distribution is named `repository-intelligence-platform` (it was `local-openclaw`) and is built with hatchling, which is build-time only. The internal packages `app` and `eval` keep their names. The isolated environment keeps them from clashing with other installed packages, and the hook runs the interpreter in Python's isolated mode (`<python> -I -c '<launcher>' review --staged`, where the launcher imports `app.cli` and exits 3 if it cannot): git runs hooks from the repository root, and without `-I` a repository with its own top-level `app/` package would shadow RIP, either failing to import or running the repository's own code instead. `-I` ignores the current directory, `PYTHONPATH` and the user site-packages. Running from a checkout still works. The MCP launch command (`python -m app.mcp_server`) is unchanged, so `.mcp.json` users need no change.

**Consequences:**

Positive:
- Staged changes are checked before they are committed, in any git repository, offline, with a file and line for each finding.
- Ordinary commits stay quiet (measured below), and a finding never re-leaks a secret: values are masked in every output.
- No new runtime dependency.
- The text output escapes control and format characters (as `\xNN` or `\u{…}`) in paths and messages, so a staged file name holding a newline, an ANSI escape or a bidi override cannot forge or erase rows in a terminal. The JSON output escapes them too.

Measured (2026-11-29; reproduce offline with `python -m eval.review`, see [Review](../architecture/backend/review.md#measuring-the-checks)):

| Set | Result |
|-----|--------|
| Planted cases | 50 cases, recall 1.000; 12 clean cases, 0 false alarms |
| This repository's history | 122 non-merge commits; 35 findings (RIP-E2 5, RIP-NOTE 3, RIP-S3 3, RIP-T1 10, RIP-T2 1, RIP-T4 13); 29 real and 6 false, so 0.049 false alarms per commit; median 0.0015 s, slowest 0.089 s per commit |
| External AI-written diffs | 119 pull-request diffs from 24 repositories (Apache-2.0, MIT, BSD-3-Clause); 22 findings (RIP-T1 3, RIP-T2 3, RIP-T4 16), all labelled real, so 0.000 false alarms per diff; median 0.0012 s, slowest 0.027 s |

The 3 RIP-NOTE findings in the history come from old commits of `cli.py`, whose help text has since moved under `backend/app/review/`.

Negative, and what the numbers do not show:
- **The secret guarantee is by file name.** RIP never requests a secret-like path's content. A secret moved into an ordinarily named file that git does not link to the secret path is read like any other file, never printed unmasked, and not flagged. That covers an untracked `.env` that was copied, and a rename below git's similarity threshold. Renames and copies that git detects (`-M -C`) are caught as RIP-S3. General secret scanning is left to gitleaks and detect-secrets. A real value copied from `.env` that has no credential shape and appears in no example file is not caught.
- **RIP-S1 and RIP-S2 were not measured on real tokens.** Credential-shaped values in the external set were masked before saving, and this repository's history has none. Their noise on real code is unmeasured.
- **RIP-T4 precision is uninformative.** All 16 external RIP-T4 findings were labelled real under a lenient reading (an expectation changed beside non-test code).
- **AI authorship of the external diffs** is evidenced by search-query matches on attribution text in the pull request, not by checking each pull request's trailer.
- **Generated and minified files are skipped by the code checks.** A file is generated by its name (`.min.js`, `.min.mjs`, `.min.cjs`, `.min.css`) or by a `dist/` or `build/` path segment; the directory rule never applies to test files. Each such file is listed by path under "Not checked (generated or minified)". An added line over 1,000 characters is skipped on its own and listed by location (`path:line`, never its content) under "Not checked (line over 1,000 characters)", so padding a line cannot hide it; the rest of the file is still checked, and removed assertions are still judged for RIP-T2, so one long line cannot hide a file.
- **Comment-only handlers count as empty** (RIP-E2), whatever the comment style. A `pytest.skip(` inside an `if` or `except` still counts as RIP-T1. Deliberate cases take an acceptance note.
- **A commented `name: value` pair in an example file** needs a digit before it counts as a value. The `NAME=value` form does not.
- **Failing open means a broken install lets commits through unchecked.** The hook says so on every such commit, including when the interpreter exists but RIP's package is gone (exit 3). Because of `-I`, RIP must be installed in its own environment (`uv tool`, `pipx` or a checkout's virtual environment); with `pip install --user` the hook would find no package and every commit would pass unchecked, with the message.
- **No GUI git client was tested.** GUI clients hide the output of a hook that succeeds, so a warning can go unseen; the install message recommends `--block` for them.
- The checks are a floor, not a guarantee. "0 findings" never means "safe", and the output says so.

**Alternatives Considered:**

- **General secret scanning:** gitleaks and detect-secrets do it better and are maintained for it. Rejected.
- **Entropy as a trigger:** in this repository's history it fired on environment-variable names, API paths and model names. Rejected; only credential shapes and values from example files trigger.
- **Parsing code structure (a syntax tree per language):** slower, language by language, and not needed for the common literal forms. Rejected by the owner.
- **Acceptance that hides the finding:** it would hide exactly what a reviewer needs to see. Rejected; accepted findings stay in the report.
- **An MCP review tool:** rejected, see above.
- **Letting a person choose whether a staged secret file blocks:** it is the one finding where waiting for a choice is too late. Rejected; RIP-S3 always blocks.
- **Renaming the internal packages for installation:** an isolated install makes it unnecessary. Rejected.
