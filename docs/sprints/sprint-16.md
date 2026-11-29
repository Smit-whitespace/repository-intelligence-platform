# Sprint 16 — AI Code Checks Before Commit

## Sprint Objective

Give a developer a neutral check of their staged changes before they commit. AI coding tools write code fast and then defend it: they can carry a secret into a test or an example file, or make a failing test pass by skipping it, removing its assertion or silencing the error. `rip review --staged` catches those patterns using only the staged diff, with no model and no network. It never reads secret files. This sprint also made RIP installable as a `rip` command.

Direction: [RIP Direction](../superpowers/specs/2026-11-28-rip-direction-design.md). Design: [AI Code Checks](../superpowers/specs/2026-11-29-ai-code-checks-design.md). Decisions: [ADR-0023](../adr/adr-0023-ai-code-checks.md).

## Architecture Changes

A new `app/review` package and a `rip` command. Nothing in the existing subsystems changed, except that the secret-file rule moved to a shared module:

```
Before Sprint 16:
    RIP runs from its checkout (python -m app.main / app.mcp_server)
    Secret-file rule private to app/workspace/service.py
    Nothing checks a commit

After Sprint 16:
    rip review --staged  (installed with uv tool / pipx; loads only app.review)
        git.py      staged paths first, then the diff with secret-like paths excluded;
                    repository config neutralized; bytes read as UTF-8
        diff.py     files, hunks, numbered lines
        secrets.py  S1-S3          weakening.py  T1-T4, E1, E2
        engine.py   acceptance notes, blocking, checked / not-checked counts
        report.py   text and JSON, masked and escaped
    rip review --install-hook [--block]
        pre-commit hook: RIP's interpreter by absolute path, isolated (-I);
        passes 0 and 1 through, fails open on anything else
    app/core/security/secret_files.py   shared secret-file rule
```

## Files Changed

| File | Action | Description |
|------|--------|-------------|
| `backend/app/review/` (12 modules) | Created | The checks, engine, report and hook ([code layout](../architecture/backend/review.md#code-layout)) |
| `backend/app/cli.py` | Created | The `rip` command |
| `backend/app/core/security/secret_files.py` | Created | The secret-file rule, shared with workspace tools |
| `backend/app/workspace/service.py` | Modified | Uses the shared rule; behaviour unchanged |
| `backend/eval/review/` | Created | Planted cases, history runner, external-set collector and runner, labels |
| `backend/eval/review/external/` | Created | 119 AI-written pull-request diffs, their licences and a notice |
| `pyproject.toml`, `uv.lock` | Modified | hatchling build system (build-time only), package `repository-intelligence-platform`, `rip` script |
| `docs/adr/adr-0023-ai-code-checks.md` | Created | The decisions |
| `docs/architecture/backend/review.md` | Created | How the checks work, their limits and the measurements |
| `README.md`, `CONTRIBUTING.md` | Modified | Install and review section; recommended linter rules alongside RIP |

## Vertical Slices

| Slice | Scope | Status |
|-------|-------|--------|
| 1 — Reading git safely | Staged paths first, then the diff excluding secret-like paths; no shell; repository config can't run commands | ✅ |
| 2 — Diff parser | Exact line numbers, renames, copies, deletions, binaries, submodules, CRLF | ✅ |
| 3 — Secret checks | S1 test asserts a secret value, S2 example file holds a real-looking value, S3 secret file staged, renamed or copied | ✅ |
| 4 — Weakening checks | T1 skipped tests, T2 removed assertions, T3 assertions that can't fail, T4 changed expected values (informational), E1 blanket suppressions, E2 broad swallowed errors | ✅ |
| 5 — Acceptance and report | Notes matched by check ID, self-acceptance labelled, masking and escaping, files not checked listed | ✅ |
| 6 — Command and hook | `rip` command, isolated install, hook that fails open when RIP can't run | ✅ |
| 7 — Planted cases and history | Recall and false alarms on this repository | ✅ |
| 8 — External set | 119 AI-written pull requests from permissively licensed repositories | ✅ |
| 9 — ADR and docs | ADR-0023, review architecture doc, install section | ✅ |

## Validation Results

| Gate | Result | Notes |
|------|--------|-------|
| Ruff | ✅ All checks passed | — |
| MyPy | ✅ No issues (`app`, `eval`) | — |
| Pytest | ✅ 958 passed, 2 skipped | — |
| Frontend | ✅ typecheck, ESLint, build, 60 Vitest tests | — |
| CI | ✅ Backend and Frontend on PR #20 | — |

Measured (2026-11-29, details in [review.md](../architecture/backend/review.md#measuring-the-checks)):

| Set | Result |
|---|---|
| Planted cases | 50 cases, recall 1.000; 12 clean cases, 0 false alarms |
| This repository's history | 122 commits, 35 findings, 29 real and 6 false: 0.049 false alarms per commit; median 0.0015 s, slowest 0.089 s |
| External set | 119 AI-written pull-request diffs from 24 repositories; 22 findings, all real: 0.000 false alarms per diff; median 0.0012 s, slowest 0.027 s |

## Known Technical Debt

- **Secret files are protected by name.** A secret moved into an ordinarily named file that git doesn't link to the secret path is read like any other file and not flagged. That covers an untracked `.env` copied elsewhere, or a rename git doesn't detect. General secret scanning is left to gitleaks and detect-secrets.
- **S1 and S2 were not measured on real tokens.** Tokens in the external set were masked before saving, and this repository has none.
- **T4's measured precision is uninformative.** All 16 external T4 findings were labelled real under a lenient reading.
- **External AI authorship** is evidenced by search matches on attribution text, not by checking each pull request's trailers.
- **A commented `name: value` line in an example file needs a digit** before it counts. The `NAME=value` form does not.
- **Exit statuses 126 and 127, and signal exits, also fail open** in the hook.
- **No GUI git client was tested.**
- **An unrecognised bundle can list many long lines** in the summary.

## Deferred Work

- **The app's review view**, and any MCP access to review designed so the authoring agent can't tune code against the checks.
- **Review on pull requests**, once the commit-time version proves itself.
- **Sprint 17: line-level citations** ([direction](../superpowers/specs/2026-11-28-rip-direction-design.md)).

## Lessons Learned

- **Reviews found real security holes at every layer.** A path like `0:.env` made git return the secret. A note for one check accepted another check's finding. A renamed `.env` leaked through the diff. The hook loaded a project's own `app/` package instead of RIP. Each one had passed the implementer's own tests.
- **Measurement found the false alarms tests missed.** Acceptance notes were read in docs, RIP's own help text was flagged, and so was a minified bundle. Together they were 17 false alarms, all fixed before the numbers were written down.
- **Every escape hatch is also a bypass.** A long-line skip, a comment-style difference and a self-written acceptance note each let checked code slip through until they were made visible or matched exactly.
- **A broken tool must not hold commits hostage.** The hook now lets a commit through with a message whenever RIP itself can't run.

---

**Sprint 16 is now FROZEN.**
