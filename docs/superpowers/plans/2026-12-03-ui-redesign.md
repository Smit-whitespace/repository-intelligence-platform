# Sprint 17 — UI Redesign Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Give RIP a new app shell (icon rail, top bar with project switcher, right code panel), four themes, and a token-based component kit; move every screen onto them; add the three small read-only backend pieces the screens need.

**Architecture:** Themes are CSS variables per theme under `[data-theme=...]`, generated into Tailwind colour and font names from one token list in `src/theme/tokens.ts`. A small `cva` kit in `components/ui` is the only place that styles primitives. The shell is a CSS grid of rail, top bar, main and an optional code panel; the code panel is lazy-loaded Monaco, read-only, fed by `GET /workspace/file`. The backend gains a fingerprint cache for repository scans, an eval-results reader, and an MCP connection helper.

**Tech Stack:** React 19, TypeScript 5.9, Tailwind 3, class-variance-authority, zustand (persist), TanStack Query 5, React Router 7, monaco-editor 0.55, Vitest + Testing Library; FastAPI, Pydantic, pytest.

**Spec:** `docs/superpowers/specs/2026-12-03-ui-redesign-design.md` (approved 2026-12-03). Read it before starting; this plan argues from it.

## Global Constraints

- No new dependencies. Allowed: what `frontend/package.json` and `pyproject.toml` already list.
- No web fonts and no runtime downloads. Fonts are system stacks only.
- No gradients, no chat bubbles, no card grids, no decorative glow, no emoji in the chrome (spec anti-goals).
- Text contrast meets WCAG AA (4.5:1) in every theme.
- Monaco is read-only and uses only the editor worker; no TS/JSON/CSS/HTML language workers.
- Sign-in (`SignIn.tsx`, code exchange before first render) behaves exactly as today.
- "Open in editor" is a `vscode://file/<absolute path>:<line>` link. RIP never starts programs for it.
- Never commit `docs/learning/`, `.mcp.json`, `.claude/`, `.eval-runs/`, `.superpowers/` or `.env`. Never read secret files.
- Commits carry no AI attribution lines of any kind.
- Commands: backend tests from `backend/` as `uv run python -m pytest -q`; types `uv run python -m mypy app eval`; lint `uv run ruff check backend` from the repository root. Frontend from `frontend/`: `npm run typecheck`, `npm run lint`, `npx vitest run`, `npm run build`.
- **Downloads need the owner's permission.** If `frontend/node_modules` or `.venv` is missing, `npm ci` / `uv sync` downloads packages: ask first. (In the cloud container both are missing today.)
- The 32 existing frontend tests keep passing, or are updated in the task that changes the screen they test, with the reason in the commit.

## Review Focus

1. **A file path with spaces, `#`, or a Windows drive in "Open in editor".** The link must open the right file: each path segment percent-encoded, backslashes turned into `/`, drive kept as `A:`. Pinned in Task 8 (`vscodeLink` tests).
2. **The same project reached by two spellings** (`A:\repo`, `a:/repo/`). The recent list must hold it once. Pinned in Task 7 (`projectKey` tests).
3. **A stale `rip-theme` value in browser storage** (`"light"`, `"dark"`, `"system"`, or garbage from a future version). The app must start in a valid theme, never blank. Pinned in Task 4 (migration tests).
4. **A hand-edited or half-written file in `.eval-runs/`.** Settings must still show the other runs, not fail the endpoint. Pinned in Task 2 (malformed-file test).
5. **A file edited without its size changing within the mtime resolution, or a deleted folder, while the Dashboard is open.** Deleted: the cached scan must not be served for a missing root (Task 1 test). Same size and mtime: only the Rescan button catches it; that is accepted and tested as the `refresh=True` path (Task 1).

---

### Task 1: Cache repository scans by tree fingerprint

**Files:**
- Modify: `backend/app/repository/service.py`
- Modify: `backend/app/api/routes/repository.py` (`repository_index`, `repository_summary`)
- Test: `backend/tests/repository/test_service.py`, `backend/tests/repository/test_api.py`

**Interfaces:**
- Produces: `RepositoryService.cached_index(root_directory: Path, *, refresh: bool = False) -> RepositoryIndex`; `RepositoryService.fingerprint(root_directory: Path) -> str`. `GET /repository/index` and `GET /repository/summary` accept `refresh: bool = Query(False)`.

The service is already a process-wide singleton (`get_repository_service` is `lru_cache`d), so the cache is an instance dict `{resolved root: (fingerprint, RepositoryIndex)}` guarded by a `threading.Lock`. `fingerprint` runs `self._scanner.scan(root)` (which raises `RepositoryScanError` for a missing root) and hashes, with sha256, the sorted `(relative_path, is_directory, st_size, st_mtime_ns)` of every entry, reading no file contents. `build_index` stays as is.

- [ ] **Step 1: Write the failing tests** in `test_service.py`:
  - `test_cached_index_reuses_scan_when_tree_unchanged`: patch `service._metadata_extractor.enrich_fast` with a counting wrapper; two `cached_index(tmp_path)` calls → enrich called once per entry total, and both results equal.
  - `test_cached_index_rescans_after_file_added`: add a file between calls → second result has `summary.files == 2`.
  - `test_cached_index_rescans_after_size_change`: rewrite `README.md` with different length → `summary.total_size_bytes` changes.
  - `test_cached_index_refresh_forces_rescan`: `refresh=True` → enrich called again though nothing changed.
  - `test_cached_index_missing_root_raises`: build cache, delete the directory, `cached_index` raises `RepositoryScanError`.
  In `test_api.py`: `test_repository_index_serves_cache_until_refresh`: write `README.md` as `"hello"`, `GET /api/v1/repository/index` (entry `is_text_file` true); overwrite it with five `\x00` bytes and restore its original `st_mtime_ns` with `os.utime(..., ns=...)`; `GET` again without `refresh` → still `is_text_file` true (cached: same size and mtime); `GET` with `refresh=true` → `is_text_file` false.
- [ ] **Step 2: Run and see them fail.** `uv run python -m pytest tests/repository -q`. Expected: `AttributeError: ... 'cached_index'`, and the API test fails on its last assertion.
- [ ] **Step 3: Implement** `fingerprint` and `cached_index`; the two routes call `cached_index(root_directory, refresh=refresh)` (`repository_summary` returns `.summary`).
- [ ] **Step 4: Run and see them pass,** plus `uv run python -m pytest tests/api -q` (OpenAPI contract unchanged: same operation IDs).
- [ ] **Step 5: Commit.** `git commit -m "feat(repository): cache scans until the tree changes"`

### Task 2: Save eval runs to `.eval-runs/` and serve the latest

**Files:**
- Create: `backend/eval/runs.py`
- Modify: `backend/eval/__main__.py`, `backend/eval/answers.py`, `backend/eval/review/__main__.py`
- Create: `backend/app/system/eval_runs.py` (reader; `app/system/__init__.py` if the package does not exist)
- Modify: `backend/app/api/routes/system.py`, `.gitignore`
- Test: `backend/tests/eval/test_runs.py`, `backend/tests/api/test_eval_runs_api.py`, `backend/tests/api/test_openapi_contract.py`

**Interfaces:**
- Produces (writer, `eval/runs.py`):
  - `EvalKind = Literal["retrieval", "answers", "review"]`
  - `EVAL_RUNS_DIR: Path`, imported from `app.system.eval_runs` (below), so the writer and the reader share one definition (`eval` already imports `app`; `app` must not import `eval`).
  - `default_run_path(kind: EvalKind, now: datetime | None = None, directory: Path = EVAL_RUNS_DIR) -> Path` → `directory / f"{kind}-{now:%Y%m%dT%H%M%SZ}.json"`, creating `directory`.
  - `run_record(kind: EvalKind, summary: Mapping[str, float | int], *, set_name: str | None = None, model: str | None = None, now: datetime | None = None) -> dict[str, object]` → `{"kind", "finished_at" (ISO 8601 UTC), "set", "model", "summary"}`; the CLIs merge this into what they already write.
- Produces (reader, `app/system/eval_runs.py`): `EVAL_RUNS_DIR = _PROJECT_ROOT / ".eval-runs"` (`_PROJECT_ROOT` from `app.core.config.provider`, the repository root); `latest_eval_runs(directory: Path) -> list[EvalRunView]`, newest run per kind, ordered retrieval, answers, review; files that are not JSON objects with a known `kind`, an ISO `finished_at` and a `summary` whose values are all numbers (not booleans) are skipped. `EvalRunView` (pydantic): `kind: str`, `finished_at: datetime`, `set: str | None`, `model: str | None`, `summary: dict[str, float]`, `file: str` (file name only).
- Produces (API): `GET /api/v1/system/eval-runs` → `{"runs": list[EvalRunView], "directory": str}`, operation ID `listEvalRuns`.

Writer details: each CLI's `--json` default becomes `None → default_run_path(kind)`, so a run with no flag still saves. The summaries are the ones each CLI already prints:
- retrieval: `summarize(report)` (`cases`, `hit_at_1`, `hit_at_3`, `hit_at_limit`, `mrr`, `recall`); `set_name=args.set`.
- answers: `summarize_scores(scores)`; `set_name=args.set`, `model=f"{model.provider}/{model.model}"`.
- review: `{"planted_recall": planted.recall, "planted_cases": planted.cases, "clean_false_alarms": planted.clean_false_alarms}` plus `"false_alarms_per_commit": rate` when history ran.
Each CLI prints `Saved: <path>` after writing.

- [ ] **Step 1: Write the failing tests.** `test_runs.py`:
  - `test_default_run_path_names_kind_and_utc_time`: `now=datetime(2026,12,3,9,5,7,tzinfo=UTC)`, `directory=tmp_path/"r"` → `tmp_path/"r"/"retrieval-20261203T090507Z.json"`, and the directory exists.
  - `test_run_record_shape`: keys exactly `{"kind","finished_at","set","model","summary"}`; `finished_at == "2026-12-03T09:05:07+00:00"`.
  `test_eval_runs_api.py` (writes files into `tmp_path`, points the reader there with `monkeypatch.setattr` on the route module's directory constant):
  - `test_latest_run_per_kind_wins`: two retrieval files (older `hit_at_1: 0.5`, newer `0.7`) and one answers file → `runs` has 2 entries, retrieval `summary["hit_at_1"] == 0.7`, order retrieval then answers.
  - `test_malformed_files_are_skipped`: add `broken.json` (`{"kind": "retrieval"`), `list.json` (`[]`), `unknown.json` (`kind: "other"`) and `text.json` (summary value `"high"`) → still 200, same runs as the valid files alone.
  - `test_missing_directory_returns_no_runs`: directory absent → `{"runs": [], "directory": ...}`.
  - `test_eval_runs_needs_token`: no `Authorization` → 401.
  Add `("GET", "/api/v1/system/eval-runs"): "listEvalRuns"` to `test_openapi_contract.py`.
- [ ] **Step 2: Run and see them fail.** `uv run python -m pytest tests/eval/test_runs.py tests/api/test_eval_runs_api.py tests/api/test_openapi_contract.py -q`. Expected: import errors / 404 / contract mismatch.
- [ ] **Step 3: Implement** `eval/runs.py`, the three CLI changes, the reader, and the route (the route reads the module-level `EVAL_RUNS_DIR` at call time, so tests can monkeypatch it). Add `.eval-runs/` to `.gitignore`; it is not ignored today.
- [ ] **Step 4: Run and see them pass,** plus `uv run python -m pytest tests/eval -q` and `uv run python -m mypy app eval`.
- [ ] **Step 5: Commit.** `git commit -m "feat(eval): save runs to .eval-runs and serve the latest per kind"`

### Task 3: MCP connection commands endpoint

**Files:**
- Create: `backend/app/system/mcp_connection.py`
- Modify: `backend/app/api/routes/system.py`
- Test: `backend/tests/api/test_mcp_connection_api.py`, `backend/tests/api/test_openapi_contract.py`

**Interfaces:**
- Produces: `mcp_connection(root_directory: str, *, python: str, backend_directory: str, windows: bool) -> McpConnection` (plain strings, so Windows paths can be tested on any OS); `McpConnection` (pydantic): `python: str`, `backend_directory: str`, `root_directory: str`, `claude_command: str`, `mcp_json: str`.
- Produces (API): `GET /api/v1/system/mcp-connection?root_directory=<abs path>` → `McpConnection`, operation ID `getMcpConnection`. The route passes `python=Path(sys.executable)`, `backend_directory=_PROJECT_ROOT / "backend"`, `windows=(os.name == "nt")`. A relative `root_directory` → 400.

Forms, as in `docs/architecture/backend/mcp-server.md`:
- `claude_command`: `claude mcp add --transport stdio --scope user --env PYTHONPATH=<backend> rip -- <python> -m app.mcp_server --root <repo>`, each path quoted: Windows `"<path>"`; POSIX `shlex.quote(path)`.
- `mcp_json`: `json.dumps({"mcpServers": {"rip": {"type": "stdio", "command": python, "args": ["-m", "app.mcp_server", "--root", repo], "env": {"PYTHONPATH": backend}}}}, indent=2)`.

- [ ] **Step 1: Write the failing tests:**
  - `test_windows_command_quotes_paths`: python `C:\RIP\.venv\Scripts\python.exe`, backend `C:\RIP\backend`, root `D:\My Repo`, `windows=True` → `claude_command == 'claude mcp add --transport stdio --scope user --env PYTHONPATH="C:\\RIP\\backend" rip -- "C:\\RIP\\.venv\\Scripts\\python.exe" -m app.mcp_server --root "D:\\My Repo"'`.
  - `test_posix_command_uses_shell_quoting`: root `/home/u/my repo` → command ends with `--root '/home/u/my repo'`; root `/home/u/repo` → ends with `--root /home/u/repo`.
  - `test_mcp_json_round_trips`: `json.loads(result.mcp_json)["mcpServers"]["rip"]["args"] == ["-m", "app.mcp_server", "--root", root]`.
  - `test_endpoint_rejects_relative_root`: `root_directory=repo` → 400.
  - `test_endpoint_returns_running_python`: 200 and `python == sys.executable`.
  Add `("GET", "/api/v1/system/mcp-connection"): "getMcpConnection"` to the contract test.
- [ ] **Step 2: Run and see them fail.** `uv run python -m pytest tests/api/test_mcp_connection_api.py tests/api/test_openapi_contract.py -q`.
- [ ] **Step 3: Implement** the function and route.
- [ ] **Step 4: Run and see them pass;** then the full backend suite, mypy and ruff (Global Constraints commands).
- [ ] **Step 5: Commit.** `git commit -m "feat(system): MCP connection commands for the active project"`

### Task 4: Theme tokens, theme store migration, ThemeProvider

**Files:**
- Create: `frontend/src/theme/tokens.ts`, `frontend/src/theme/resolveTheme.ts`
- Modify: `frontend/src/assets/styles.css`, `frontend/tailwind.config.ts`, `frontend/src/stores/themeStore.ts`, `frontend/src/app/providers/ThemeProvider.tsx`
- Test: `frontend/src/theme/tokens.test.ts`, `frontend/src/theme/resolveTheme.test.ts`, `frontend/src/stores/themeStore.test.ts`, `frontend/src/app/providers/ThemeProvider.test.tsx`

**Interfaces:**
- Produces:
  - `COLOR_TOKENS` (readonly tuple, `as const`): `background`, `foreground`, `surface`, `surface-raised`, `muted`, `muted-foreground`, `border`, `border-strong`, `accent`, `accent-foreground`, `focus`, `selection`, `success`, `warning`, `danger`, `diff-add`, `diff-remove`, `code-background`. `FONT_TOKENS`: `ui`, `prose`, `mono`. Each maps to `--color-<name>` (a space-separated HSL triplet such as `220 14% 10%`, no `hsl()` and no alpha, so Tailwind's `/<alpha-value>` works) and `--font-<name>`.
  - `ThemeChoice = "system" | "workbench-light" | "workbench-dark" | "paper" | "instrument"`; `ResolvedTheme = Exclude<ThemeChoice, "system">`; `DARK_THEMES: ReadonlySet<ResolvedTheme>` = workbench-dark, instrument.
  - `resolveTheme(choice: ThemeChoice, systemDark: boolean): ResolvedTheme`.
  - `useThemeStore`: `{ theme: ThemeChoice; setTheme(theme: ThemeChoice): void }`, persist name `rip-theme`, `version: 1`, `migrate` mapping `"light"→"workbench-light"`, `"dark"→"workbench-dark"`, `"system"→"system"`, anything else → `"workbench-dark"`. Default `"workbench-dark"`.
  - `ThemeProvider` sets `document.documentElement.dataset.theme = resolved`, toggles class `dark` for dark themes, and re-resolves on `prefers-color-scheme` change while the choice is `system`.
  - Tailwind: `colors[name] = "hsl(var(--color-<name>) / <alpha-value>)"` for every `COLOR_TOKENS` entry (generated from the array in `tailwind.config.ts`); `fontFamily.sans/prose/mono = "var(--font-ui|prose|mono)"`; `borderRadius` stays on `--radius`/`--radius-sm`. The old names (`accent-blue`, `accent-purple`, `accent-cyan`, `primary`, `divider`, `surface-secondary`) are removed; nothing in `src` uses them today.

CSS: one block per theme; the Workbench dark block's selector is `:root, [data-theme="workbench-dark"]` so the first paint before React is the default. `body`, `::selection`, the focus ring and scrollbars use the tokens. Paper's `--font-prose`: `"Iowan Old Style", "Palatino Linotype", Palatino, Georgia, serif`. All `--font-mono`: `ui-monospace, "Cascadia Code", "SF Mono", Menlo, Consolas, monospace`. Palette values are the builder's (spec), within the anti-goals; Instrument is navy with a teal accent; Paper is a warm off-white.

The theme picker is not exposed yet: Settings keeps today's control until Task 13, so un-migrated screens are only ever seen in Workbench dark, which matches today's look.

- [ ] **Step 1: Write the failing tests.**
  - `tokens.test.ts` reads `src/assets/styles.css` with `node:fs` and parses each `[data-theme="..."]` block:
    - `every theme defines every token`: for each of the four themes, the set of `--color-*`/`--font-*` names equals `COLOR_TOKENS`/`FONT_TOKENS`.
    - `text meets WCAG AA`: for each theme, contrast ≥ 4.5 for (`foreground`,`background`), (`foreground`,`surface`), (`muted-foreground`,`background`), (`muted-foreground`,`surface`), (`accent-foreground`,`accent`), (`danger`,`background`). Compute relative luminance from the HSL triplet in the test.
    - `paper answers use a serif`: Paper's `--font-prose` ends with `serif` and does not end with `sans-serif`.
  - `resolveTheme.test.ts`: `("system", true) → "workbench-dark"`, `("system", false) → "workbench-light"`, `("paper", true) → "paper"`, `("instrument", false) → "instrument"`.
  - `themeStore.test.ts` (replace the current test): default is `"workbench-dark"`; with `localStorage["rip-theme"] = '{"state":{"theme":"light"},"version":0}'` then `useThemeStore.persist.rehydrate()` → `"workbench-light"`; `"dark"` → `"workbench-dark"`; `"neon"` → `"workbench-dark"`; and `'{"state":{"theme":"neon"},"version":1}'` (a bad value at the current version, which `migrate` never sees) → `"workbench-dark"`, so the store's `merge` also validates the theme.
  - `ThemeProvider.test.tsx`: render with theme `"instrument"` → `document.documentElement.dataset.theme === "instrument"` and class `dark` present; set `"paper"` → `dark` absent; with `"system"` and a mocked `matchMedia` whose listener then fires `matches: false` → `"workbench-light"`.
- [ ] **Step 2: Run and see them fail.** `npx vitest run src/theme src/stores/themeStore.test.ts src/app/providers`.
- [ ] **Step 3: Implement** tokens, CSS blocks, Tailwind mapping, store migration, provider.
- [ ] **Step 4: Run all frontend checks** (typecheck, lint, vitest, build). Expected: all pass; the app looks as before in Workbench dark apart from colours the old components hard-code.
- [ ] **Step 5: Commit.** `git commit -m "feat(ui): theme tokens for Workbench, Paper and Instrument"`

### Task 5: Component kit

**Files:**
- Modify: `frontend/src/components/ui/Button.tsx`
- Create in `frontend/src/components/ui/`: `Panel.tsx`, `PageHeader.tsx`, `Badge.tsx`, `Field.tsx` (exports `Input`, `Textarea`, `Select`, `Label`), `KeyValueList.tsx`, `Table.tsx`, `CopyBlock.tsx`
- Modify: `frontend/src/components/common/{EmptyState,LoadingState,ApiErrorState,ErrorBoundary,SignIn}.tsx` onto tokens and kit
- Test: `frontend/src/components/ui/kit.test.tsx`

**Interfaces (Produces):**
- `Button`: props `ButtonHTMLAttributes & { variant?: "primary" | "secondary" | "ghost" | "danger"; size?: "sm" | "md" | "icon" }`, defaults `primary`, `md`; `buttonVariants` (cva) exported for links styled as buttons.
- `Panel({ title?: string; actions?: ReactNode; children })`: a `<section>` with a hairline border, no shadow, title as `<h2>`.
- `PageHeader({ title: string; description?: ReactNode; actions?: ReactNode })`: `<h1>` + muted description.
- `Badge({ tone?: "neutral" | "accent" | "success" | "warning" | "danger"; children })`.
- `KeyValueList({ items: { label: string; value: ReactNode }[] })`: a `<dl>` of rows.
- `Table`, `THead`, `TBody`, `Tr`, `Th`, `Td`: thin styled wrappers; numbers right-aligned via `Td numeric`.
- `CopyBlock({ label: string; value: string })`: `<pre>` in `font-mono` with a "Copy" button calling `navigator.clipboard.writeText(value)`; the button reads "Copied" for 2 s; on rejection shows "Copy failed".

No component in the kit names a colour; all colours come from token classes (`bg-surface`, `text-muted-foreground`, `border-border`, …).

- [ ] **Step 1: Write the failing tests** in `kit.test.tsx`:
  - `Button` with `variant="danger"` has class `bg-danger`; with `size="icon"` and no children still renders an accessible name from `aria-label`.
  - `PageHeader title="Settings"` renders `getByRole("heading", { level: 1, name: "Settings" })`.
  - `CopyBlock`: click "Copy" → `navigator.clipboard.writeText` called with `value`, button text becomes "Copied"; with `writeText` rejecting → "Copy failed".
  - `KeyValueList` renders each label as `<dt>` and value as `<dd>`.
- [ ] **Step 2: Run and see them fail.** `npx vitest run src/components/ui`.
- [ ] **Step 3: Implement** the kit and move the `common` components onto it.
- [ ] **Step 4: Run all frontend checks.**
- [ ] **Step 5: Commit.** `git commit -m "feat(ui): token-based component kit"`

### Task 6: App shell — rail and top bar

**Files:**
- Create: `frontend/src/components/layout/Rail.tsx`, `frontend/src/components/layout/TopBar.tsx`
- Modify: `frontend/src/components/layout/AppShell.tsx`, `frontend/src/app/router/router.tsx`, `frontend/src/stores/uiStore.ts`
- Delete: `frontend/src/components/layout/{Sidebar,Header,StatusBar}.tsx`
- Test: `frontend/src/app/App.test.tsx`

**Interfaces:**
- Produces: rail items, in order: Chat `/chat`, Editing `/editing`, Dashboard `/dashboard`, Projects `/projects`; Settings `/settings` pinned at the bottom. Each is a `NavLink` with `aria-label` = its name and a `title` tooltip; icons from `lucide-react` (builder's choice). The active item is marked by `aria-current="page"` and a token-coloured indicator, not a gradient.
- Produces: `TopBar` shows, left to right: the RIP mark (logo, `alt="RIP"`, `title="Repository Intelligence Platform"`), the project switcher slot (this task: a button labelled with the active project's name, or "Open a project", that navigates to `/projects`; Task 7 replaces its behaviour), and on the right the backend status text and `"<provider>: <model>"`. The status strings stay exactly as `StatusBar` has them today ("Checking backend", "Backend connected", "Backend connected · not signed in", "Backend unavailable", "Backend status unknown").
- Produces: `uiStore` loses `sidebarCollapsed`/`toggleSidebar` (Task 8 adds code-panel state).
- Router: `/repository` becomes `<Navigate to="/dashboard" replace />`; the `RepositoryPage` import goes in Task 12 with the file.

- [ ] **Step 1: Update `App.test.tsx`** to the new shell: "bootstraps the application shell" finds `getByRole("img", { name: "RIP" })` and the status text "Backend connected · not signed in"; "routes to workspace pages" clicks links `Settings`, `Projects` (was `Repository`; heading becomes "Projects"), `Editing`, and asserts a link named `Dashboard` and one named `Chat` exist and that no link named `Search` exists; new test "redirects /repository to the dashboard" renders at `/repository` and finds the Dashboard heading.
- [ ] **Step 2: Run and see them fail.** `npx vitest run src/app/App.test.tsx`.
- [ ] **Step 3: Implement** rail, top bar, grid `grid-cols-[56px_minmax(0,1fr)]` × `grid-rows-[48px_1fr]`, routes; rename the Projects page heading to "Projects".
- [ ] **Step 4: Run all frontend checks.**
- [ ] **Step 5: Commit.** `git commit -m "feat(ui): icon rail and top bar replace the sidebar"`

### Task 7: Recent projects and the project switcher

**Files:**
- Create: `frontend/src/stores/recentProjectsStore.ts`, `frontend/src/components/layout/ProjectSwitcher.tsx`
- Modify: `frontend/src/components/layout/TopBar.tsx`, `frontend/src/features/projects/ProjectsPage.tsx` (remember on open only; restyle is Task 11)
- Test: `frontend/src/stores/recentProjectsStore.test.ts`, `frontend/src/components/layout/ProjectSwitcher.test.tsx`

**Interfaces:**
- Produces:
  - `RecentProject = ProjectInfo & { opened_at: string }`.
  - `projectKey(rootDirectory: string): string` — backslashes → `/`, trailing `/` removed (but `/` and `A:/` kept), lowercased when it starts with a drive letter (`/^[A-Za-z]:/`).
  - `useRecentProjectsStore`: `{ projects: RecentProject[]; remember(project: ProjectInfo, now?: Date): void; remove(rootDirectory: string): void }`, persist name `rip-recent-projects`, `MAX_RECENT_PROJECTS = 10`, most recent first, de-duplicated by `projectKey`.
  - `useProjectAvailability(rootDirectory: string | null): "available" | "missing" | "unknown"` — `useProjectInfo` result; an `ApiError` with status 404 → `"missing"`, success → `"available"`, else `"unknown"`.
  - `ProjectSwitcher`: a button (accessible name `Project: <name>` or `Open a project`) that opens a listbox of recent projects plus "Open another folder…" (navigates to `/projects`). Picking an available project calls `setActiveProject` and `remember`; a missing one is shown disabled with the text "Missing" and is not selectable. Escape and outside click close it.
- `ProjectsPage`: after a successful open, call `remember(project)` next to the existing `setActiveProject`.

- [ ] **Step 1: Write the failing tests.** Store:
  - `projectKey("A:\\repo\\") === projectKey("a:/repo")`; `projectKey("/home/u/Repo") !== projectKey("/home/u/repo")`; `projectKey("/") === "/"`.
  - Remembering `A:\repo` then `a:/repo/` keeps one entry, the latest first, with the later `opened_at`.
  - Remembering 11 distinct projects keeps 10; the oldest is dropped.
  - `remove` drops the matching entry by key.
  Switcher (mock `@/lib/api/endpoints` like `ProjectsPage.test.tsx`):
  - With two recents and `projectInfo` rejecting `new ApiError("not found", 404)` for the second: open the switcher → the second option has text "Missing" and `aria-disabled="true"`; clicking the first sets `useProjectStore.getState().activeProject.root_directory`.
  - Pressing Escape closes the list.
- [ ] **Step 2: Run and see them fail.** `npx vitest run src/stores/recentProjectsStore.test.ts src/components/layout`.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run all frontend checks.**
- [ ] **Step 5: Commit.** `git commit -m "feat(ui): recent projects and the top-bar project switcher"`

### Task 8: Code panel

**Files:**
- Create in `frontend/src/features/code/`: `CodePanel.tsx`, `MonacoView.tsx`, `monacoSetup.ts`, `fileWindow.ts`, `vscodeLink.ts`
- Modify: `frontend/src/stores/uiStore.ts`, `frontend/src/components/layout/AppShell.tsx`, `frontend/src/lib/api/endpoints.ts`, `frontend/src/lib/api/queries.ts`, `frontend/src/types/api.ts`
- Test: `frontend/src/features/code/fileWindow.test.ts`, `vscodeLink.test.ts`, `CodePanel.test.tsx`

**Interfaces:**
- Consumes: `GET /workspace/file?root_directory&path&start_line&end_line` → `FileContent { path, start_line, end_line, total_lines, content, truncated, next_start_line }` (add the type).
- Produces:
  - `CodeTarget = { rootDirectory: string; path: string; line: number | null }`.
  - `uiStore`: `codePanel: CodeTarget | null`, `codePanelMaximized: boolean`, `openFile(target: CodeTarget): void`, `closeCodePanel(): void` (also clears maximized), `toggleCodePanelMaximized(): void`. Not persisted.
  - `api.readFile(rootDirectory, path, startLine, endLine)`; `useFileWindow(target: CodeTarget | null, window: LineWindow)`.
  - `WINDOW_LINES = 2000`; `LineWindow = { start: number; end: number }`; `initialWindow(line: number | null): LineWindow` → `line` null → `{1, 2000}`; else `start = max(1, line − 999)`, `end = start + 1999`. `nextWindow(loaded: LineWindow, total: number): LineWindow | null` (null when `loaded.end >= total`); `previousWindow(loaded: LineWindow): LineWindow | null` (null when `loaded.start === 1`).
  - `vscodeLink(rootDirectory: string, relativePath: string, line: number | null): string` → `vscode://file/` + absolute path with `/` separators, each segment `encodeURIComponent`-encoded except a leading drive `X:` kept literal, + `:line` when given. POSIX absolute paths start with `/` (so `vscode://file//home/...` is wrong: join as `vscode://file` + `/home/...`).
  - `CodePanel`: header with the path (monospace, truncated from the left), "Open in editor" (an `<a href={vscodeLink(...)}>`), maximize toggle (`aria-pressed`), close button. Body: `MonacoView` (lazy, `React.lazy`) read-only, `lineNumbers` offset to the loaded window's first line, target line revealed in centre and highlighted. A footer line reads `Lines a–b of N` when the file goes on beyond the loaded range. Scrolling within 50 lines of either edge of the loaded range loads the adjacent window and joins it (keeping the scroll position). Loading errors render `ApiErrorState` inside the panel (a non-text or too-large file gives the backend's message).
  - `MonacoView({ value, firstLineNumber, revealLine, language, onNearEdge })`: the only file that imports Monaco. `monacoSetup.ts` imports `monaco-editor/esm/vs/editor/editor.api`, `monaco-editor/esm/vs/basic-languages/monaco.contribution`, sets `self.MonacoEnvironment.getWorker` to the editor worker only (`?worker` import), and defines one Monaco theme per `ResolvedTheme` from the computed CSS tokens; the theme follows `ThemeProvider` changes.
  - `AppShell`: when `codePanel` is set, the main area splits `minmax(0,1fr) minmax(360px,45%)`; when maximized the panel takes the whole main area (rail and top bar stay).
- Language detection: file extension → Monaco language id via a small map (`.py`, `.ts/.tsx`, `.js/.jsx`, `.json`, `.md`, `.css`, `.html`, `.yml/.yaml`, `.toml`, `.sh`, `.go`, `.rs`, `.java`, `.cs`, `.sql`); unknown → `plaintext`.

- [ ] **Step 1: Write the failing tests.**
  - `fileWindow.test.ts`: `initialWindow(null)` → `{1,2000}`; `initialWindow(10)` → `{1,2000}`; `initialWindow(5000)` → `{4001,6000}`; `nextWindow({1,2000}, 2000)` → `null`; `nextWindow({1,2000}, 4500)` → `{2001,4000}`; `previousWindow({4001,6000})` → `{2001,4000}`; `previousWindow({1,2000})` → `null`.
  - `vscodeLink.test.ts`: `("A:\\repo", "src/app.ts", 12)` → `"vscode://file/A:/repo/src/app.ts:12"`; `("/home/u/my repo", "a#b.ts", null)` → `"vscode://file/home/u/my%20repo/a%23b.ts"`; `("C:\\Work Dir\\x", "docs/read me.md", 3)` → `"vscode://file/C:/Work%20Dir/x/docs/read%20me.md:3"`.
  - `CodePanel.test.tsx` (mock `./MonacoView` to render `<pre data-first-line={firstLineNumber}>{value}</pre>`, mock `api.readFile`): `openFile({rootDirectory:"A:/repo", path:"src/a.py", line: 3000})` → `readFile` called with start 2001, end 4000; the link has `href="vscode://file/A:/repo/src/a.py:3000"`; with `total_lines: 9000` the footer reads `Lines 2001–4000 of 9000`; clicking close sets `codePanel` to null; maximize toggles `aria-pressed`; `readFile` rejecting `new ApiError("File is not text", 415)` shows "File is not text".
- [ ] **Step 2: Run and see them fail.** `npx vitest run src/features/code`.
- [ ] **Step 3: Implement.** Check `npm run build`: Monaco must be in its own lazy chunk (not in the entry chunk) and the build output must contain one editor worker and no `ts.worker`, `json.worker`, `css.worker` or `html.worker`.
- [ ] **Step 4: Run all frontend checks; then by hand** (`npm run dev` with the backend): open a large file at a line, scroll past both edges, switch themes in devtools (`dataset.theme`), click "Open in editor" with VS Code installed.
- [ ] **Step 5: Commit.** `git commit -m "feat(ui): read-only code panel with Open in editor"`

### Task 9: Chat screen

**Files:**
- Modify: `frontend/src/features/chat/ChatPage.tsx`, `frontend/src/features/chat/MarkdownMessage.tsx`
- Test: `frontend/src/features/chat/ChatPage.test.tsx`, `MarkdownMessage.test.tsx`

**Interfaces:** Consumes the kit (Task 5). No new exports.

Layout: questions render as a plain prompt line (muted label "You", the text in `font-sans`), answers as a document (`font-prose`, full width, readable measure ~72ch); no avatars, no bubbles, no gradient send/stop buttons (use `Button` primary/secondary `size="icon"`). The index-status pill, errors (`text-danger` on `bg-danger/10`), and the composer use tokens. `MarkdownMessage` code blocks use `bg-code-background` and `font-mono`. Every existing label and message string stays (tests query them: "Chat query", "Updating index (3 files)…", error texts).

- [ ] **Step 1: Add a test** to `ChatPage.test.tsx`: `"renders answers as documents, not bubbles"` — `MessageBlock` gets `data-message-role="question" | "answer"`; after an answer, the answer element has class `font-prose`, and neither the question nor the answer element's class contains `bg-` or `rounded`. Update `MarkdownMessage.test.tsx` assertions that check hex colours, if any, to token classes.
- [ ] **Step 2: Run and see it fail.** `npx vitest run src/features/chat`.
- [ ] **Step 3: Restyle.**
- [ ] **Step 4: Run all frontend checks.**
- [ ] **Step 5: Commit.** `git commit -m "feat(ui): chat reads as a document"`

### Task 10: Editing screen

**Files:**
- Create: `frontend/src/features/editing/firstChangedLine.ts`
- Modify: `frontend/src/features/editing/EditingPage.tsx`
- Test: `frontend/src/features/editing/firstChangedLine.test.ts`, `frontend/src/features/editing/EditingPage.test.tsx` (new)

**Interfaces:**
- Consumes: `useUiStore().openFile` (Task 8), kit (Task 5).
- Produces: `firstChangedLine(diff: string): number | null` — the new-file start line `c` of the first `@@ -a,b +c,d @@` hunk header; `null` when none.

Restyle onto `PageHeader`, `Panel`, `Badge` (status tones: pending → accent, applied → success, rejected → neutral, rolled_back → warning), `Table` for validation results; diff lines use `bg-diff-add/…` and `bg-diff-remove/…`. In a proposal's file list, a `modify` file's path is a button that calls `openFile({ rootDirectory: root, path, line: firstChangedLine(diff) })`; a `create` file's path is plain text (the file is not on disk yet).

- [ ] **Step 1: Write the failing tests.** `firstChangedLine("@@ -10,3 +12,4 @@\n x")` → `12`; `firstChangedLine("--- a\n+++ b\n@@ -0,0 +1 @@\n+x")` → `1`; `firstChangedLine("")` → `null`. `EditingPage.test.tsx` (mock endpoints with one pending proposal holding a `modify` and a `create` file): clicking the `modify` path sets `useUiStore.getState().codePanel` to `{ rootDirectory, path, line: 12 }`; the `create` path is not a button.
- [ ] **Step 2: Run and see them fail.** `npx vitest run src/features/editing`.
- [ ] **Step 3: Implement and restyle.**
- [ ] **Step 4: Run all frontend checks.**
- [ ] **Step 5: Commit.** `git commit -m "feat(ui): editing screen on the kit; changed files open in the code panel"`

### Task 11: Projects screen

**Files:**
- Modify: `frontend/src/features/projects/ProjectsPage.tsx`
- Test: `frontend/src/features/projects/ProjectsPage.test.tsx`

**Interfaces:** Consumes `useRecentProjectsStore`, `useProjectAvailability` (Task 7), kit.

The page has two parts: "Open a folder" (today's form, label "Project root directory" unchanged) and "Recent projects" (a `Table`: name, path, last opened, availability; row actions "Open" — disabled when missing — and "Remove"). An empty recent list shows `EmptyState` "No recent projects".

- [ ] **Step 1: Add tests:** with two recents, clicking "Remove" on the first leaves one row; the existing "refreshes the index state after opening a project" test still passes and the opened project appears first in the recent table.
- [ ] **Step 2: Run and see them fail.** `npx vitest run src/features/projects`.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run all frontend checks.**
- [ ] **Step 5: Commit.** `git commit -m "feat(ui): projects screen with recent projects"`

### Task 12: Dashboard

**Files:**
- Modify: `frontend/src/features/dashboard/DashboardPage.tsx`
- Create: `frontend/src/features/dashboard/repositoryStats.ts` (moved from `RepositoryPage.tsx`'s `languageStats` and the largest/recent selection)
- Delete: `frontend/src/features/repository/RepositoryPage.tsx`; remove its import from `router.tsx`
- Modify: `frontend/src/lib/api/endpoints.ts`, `queries.ts` (`repositoryIndex(root, { refresh })`)
- Test: `frontend/src/features/dashboard/repositoryStats.test.ts`, `DashboardPage.test.tsx` (new)

**Interfaces:**
- Consumes: `GET /repository/index?refresh=` (Task 1), recent projects (Task 7), `openFile` (Task 8).
- Produces: `repositoryStats(entries: RepositoryEntry[], limit = 8): { files: number; textFiles: number; languages: { language: string; files: number; bytes: number }[]; largest: RepositoryEntry[]; recent: RepositoryEntry[] }`; `useRescanRepository(rootDirectory)` mutation that calls `api.repositoryIndex(root, { refresh: true })` and writes the result into the `repositoryIndex` query cache.

Layout (no tile grid): `PageHeader` "Dashboard" with the project filter as its action — a `Select` over recent projects, defaulting to the active project, view-only (does not call `setActiveProject`); missing projects are listed with "(missing)" and, when selected, show `EmptyState` "This folder no longer exists" with a "Remove from recent" button, and no scan request is made. Below: a `KeyValueList` of facts (backend, provider, active model, version, index state via `indexingLabel`), then `Panel`s with `Table`s for languages, largest files, recently changed files; file names in the last two are buttons calling `openFile({ rootDirectory: selected, path: relative_path, line: null })`. A "Rescan" button (`secondary`) in the statistics panel header. With no recent projects and no active project: `EmptyState` "Open a project to see its statistics" linking to `/projects`.

- [ ] **Step 1: Write the failing tests.** `repositoryStats`: three files with `language` set in the fixture (`a.py` python 10 B, `b.py` python 30 B, `c.ts` typescript 20 B) and one directory → `files 3`, languages sorted by files then bytes (`python` 2 files 40 B first), `largest[0].relative_path === "b.py"`. `DashboardPage.test.tsx` (mock endpoints): selecting a second recent project in the filter requests its index but leaves `activeProject` unchanged; a missing project (`projectInfo` 404) shows "This folder no longer exists" and `repositoryIndex` is never called for it; clicking "Rescan" calls `repositoryIndex` with `{ refresh: true }`; clicking a largest-file name sets `codePanel.path`.
- [ ] **Step 2: Run and see them fail.** `npx vitest run src/features/dashboard`.
- [ ] **Step 3: Implement;** delete `RepositoryPage.tsx`.
- [ ] **Step 4: Run all frontend checks.**
- [ ] **Step 5: Commit.** `git commit -m "feat(ui): dashboard absorbs repository statistics, with a project filter"`

### Task 13: Settings

**Files:**
- Create: `frontend/src/features/settings/{ThemeSection,McpSection,AccuracySection}.tsx`
- Modify: `frontend/src/features/settings/SettingsPage.tsx`, `frontend/src/lib/api/endpoints.ts`, `queries.ts`, `frontend/src/types/api.ts`
- Test: `frontend/src/features/settings/SettingsPage.test.tsx` (new), `frontend/src/lib/api/endpoints.test.ts`

**Interfaces:**
- Consumes: `GET /system/eval-runs` (Task 2), `GET /system/mcp-connection` (Task 3), `useThemeStore` (Task 4), `CopyBlock` (Task 5).
- Produces: `api.evalRuns()`, `api.mcpConnection(rootDirectory)`, `useEvalRuns()`, `useMcpConnection(rootDirectory | null)`; types `EvalRun`, `EvalRunsResponse`, `McpConnection` mirroring the backend.

Sections, in order, each a `Panel`: **Models** (today's primary-model and effective-models content, restyled; strings unchanged), **Theme** (a radio group: System, Workbench light, Workbench dark, Paper — "light only", Instrument — "dark only"), **MCP** (with an active project: short line "Connect an agent to <project name>", `CopyBlock` "Claude Code command" and `CopyBlock` ".mcp.json"; without: "Open a project to get its connection commands"), **Accuracy** (a `Table` per run kind with its date, set and model; metric labels and order: retrieval — Hit@1, Hit@3, MRR, Recall, Questions; answers — Coverage, Invented names, Refusals, Answers; review — Planted recall, Clean false alarms, False alarms per commit; fractions shown as percentages, MRR to 2 decimals; unknown summary keys are not shown; with no runs: "No eval runs yet. Run `python -m eval --root <path>` from `backend/`; results are saved to `.eval-runs/`."). No "coming soon" anywhere.

- [ ] **Step 1: Write the failing tests.** `endpoints.test.ts`: `api.mcpConnection("A:/repo")` requests `/api/v1/system/mcp-connection?root_directory=A%3A%2Frepo`; `api.evalRuns()` requests `/api/v1/system/eval-runs`. `SettingsPage.test.tsx`: choosing "Paper" sets `useThemeStore.getState().theme === "paper"`; with a retrieval run `{hit_at_1: 0.7, mrr: 0.512}` the table shows "70%" and "0.51"; with no runs the "No eval runs yet" text shows; with an active project the MCP `CopyBlock` shows the `claude_command` from the mocked response; the page contains no text matching `/coming soon/i`. Update `App.test.tsx` only if its Settings assertions changed.
- [ ] **Step 2: Run and see them fail.** `npx vitest run src/features/settings src/lib/api`.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run all frontend checks; by hand,** switch through all five theme choices on every screen and fix any token that reads badly.
- [ ] **Step 5: Commit.** `git commit -m "feat(ui): settings with themes, MCP commands and accuracy"`

### Task 14: Hard-coded colour guard, docs and roadmap

**Files:**
- Create: `frontend/src/test/colourGuard.ts`, `frontend/src/test/colourGuard.test.ts`
- Modify: `docs/architecture/frontend/overview.md`, `docs/roadmap/README.md`, `docs/architecture/backend/retrieval.md`, `docs/architecture/backend/chat.md` (eval `--json` default), `README.md` (screens list, if it names the old Search page)

**Interfaces:**
- Produces: `findHardcodedColours(source: string): { line: number; match: string }[]`. Flags: hex colours `#rgb`, `#rgba`, `#rrggbb`, `#rrggbbaa` directly after a quote, backtick, `[`, `(` or `:` (not after a space, so prose like "issue #123" passes); `rgb(`/`rgba(`/`hsl(`/`hsla(` not followed by `var(`; Tailwind arbitrary colour classes `(bg|text|border|ring|outline|fill|stroke|from|via|to|divide|shadow|decoration|caret|accent|placeholder)-\[(#|rgb|hsl)`; and any `bg-gradient-` class (anti-goal).

- [ ] **Step 1: Write the failing tests.** Unit: flags `className="bg-[#0A0F1E]"`, `color: "#fff"`, `"rgba(255,255,255,0.06)"`, `"bg-gradient-to-r"`; does not flag `href="#section"`, `hsl(var(--color-accent))`, `"bg-surface"`, `"issue #123"`. Whole-tree: for every `src/**/*.{ts,tsx}` except `*.test.*` and `src/test/**`, `findHardcodedColours` returns `[]`; the failure message lists `file:line match` for each hit.
- [ ] **Step 2: Run and see what still fails.** `npx vitest run src/test/colourGuard.test.ts`. Expected: the unit tests fail before Step 3; after Step 3 the whole-tree test lists any colours the screen tasks missed.
- [ ] **Step 3: Implement the guard and fix every remaining hit** by moving it to a token.
- [ ] **Step 4: Update docs:** the frontend overview (shell, tokens, kit, themes, code panel, the guard); the roadmap's sprint order (17 UI redesign, 18 line-level citations, 19 model-based review, 20 code graph, 21 report mode; after 21 development pauses; later: saving to disk, then voice); eval docs: runs save to `.eval-runs/` by default and Settings shows the latest.
- [ ] **Step 5: Run every check** (backend suite, mypy, ruff; frontend typecheck, lint, vitest, build). Expected: all pass.
- [ ] **Step 6: Commit.** `git commit -m "feat(ui): guard against hard-coded colours; docs for the new shell"`
