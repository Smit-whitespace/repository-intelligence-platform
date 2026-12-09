# Validation Workflow

> **Status:** Complete
> **Last Updated:** Sprint 18

---

## Gates

Three backend validation gates must pass before any sprint can be declared frozen, and the frontend gates below must pass for any sprint that touches the frontend. The backend gates run from the `backend/` directory.

## Ruff

```bash
uv run ruff check app tests scripts eval
```

Ruff may also be run from the repository root:

```bash
uv run ruff check backend/app backend/tests backend/scripts backend/eval
```

Checks: style, formatting, import sorting, common errors.

## MyPy

```bash
uv run python -m mypy app
```

Checks: type correctness across the entire backend.

> [!NOTE] Pre-existing type errors in scripts are excluded from gate requirements. Only `backend/app/` type correctness is enforced.

## Pytest

```bash
uv run python -m pytest tests -q
```

Runs all backend tests. Pre-existing test failures are documented in sprint freeze reports and do not block progress on unrelated changes.

> [!WARNING] On Windows, running `uv` itself from the repository root can fail with `uv trampoline failed to canonicalize script path`. This is an environment/tooling quirk, not an application failure — run the gates from `backend/`, or invoke the project virtual environment directly (`.venv\Scripts\python.exe -m pytest tests -q`).

## Frontend

Run from `frontend/`:

```bash
npm run typecheck
npm run lint
npm test
npm run test:rendered
npm run build
```

`npm test` runs Vitest. `npm run test:rendered` is separate, because it needs a real browser.

### Rendered checks

Some things only show in a browser: a selection hidden under another highlight, or a state drawn in nearly the colour of the code. `npm run test:rendered` (Playwright) opens a small page, `frontend/rendered.html`, in each of the four themes and measures the pixels Chrome drew. The page is the kept example of the code panel's states; it is not part of the production build. Reference screenshots are not committed, because fonts differ between Windows and the CI machine, so each check compares colours inside one screenshot (contrast of at least 3:1 for the selection and the cited lines' bar, 4.5:1 for selected text, and the diff's `+` and `-` must be there). Every measurement is printed as a `MEASURED` line before it is checked, so the margins can be read from the output. Details: [Frontend overview](../architecture/frontend/overview.md#rendered-checks).

- **It uses the Chrome that is installed.** The ubuntu CI image has it; on your machine, install Google Chrome if it is missing. Do not run `playwright install`: this project downloads no browser.
- **It starts its own Vite server** on port 4179, so nothing needs to be running.
- **CI runs it as its own step**, "Rendered checks", between Vitest and the build. It had not run in CI before Sprint 18's pull request, so that run is its first proof there.

## Evaluation commands

These measure quality rather than guard a merge. Run them from `backend/`. The first three save their result under `.eval-runs/`, which is not committed; the model review below saves where `--json` says.

```bash
uv run python -m eval --help
uv run python -m eval.citations --help
uv run python -m eval.review --history-repo .. --limit 200
```

The model's review of a staged change is measured by `eval.review.opinion`. It calls the configured review model, so it needs that model running on this machine and is never part of CI:

```bash
python -m eval.review.opinion run --set tuning|holdout|planted|external --json PATH [--only NAME]
python -m eval.review.opinion sample --runs PATH... --dir DIR [--size 50]
python -m eval.review.opinion summary --runs PATH... [--dir DIR]
```

`run` saves after every case and continues an existing file; a file is only continued with the same set, model, place and version of the code (`--mixed-code` overrides the last), and a case that failed is run again. A change with no source to show the model counts as failed. Every rate is over the number of cases the set has, so a half-run file starts with `INCOMPLETE` and failed or unrun cases count as misses. `holdout` is the set to believe: its 24 fix commits were not looked at while the prompts were written, while `tuning` was. Each fix commit is reviewed reversed (the bug is back) and forward (the fix itself, where nothing is wrong). The external set is other people's diffs saved with 3 lines of context, not the 12 a staged change gets, so the model sees less around each change there. `sample` writes the cases and "what changed" lines to judge, without the model or set they came from, and refuses to draw again over an existing sample. Answers go in `case-labels.json` and `line-labels.json` in the same folder. `summary` prints `not labelled` for any number that needs an answer nobody gave.

## Pre-commit

If pre-commit is installed:

```bash
uv run pre-commit run --all-files
```

## Interpretation

| Result | Action |
|--------|--------|
| Ruff passes | Proceed |
| Ruff fails | Fix style issues before proceeding |
| MyPy passes | Proceed |
| MyPy fails | Fix type errors before proceeding |
| Pytest all pass | Full confidence |
| Pytest pre-existing failure | Verify it's not related to your change |

## CI (Planned)

CI pipeline will run all three gates on push and pull request.
