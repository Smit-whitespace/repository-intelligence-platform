# Sprint 17 — UI Redesign

## Sprint Objective

RIP's UI was built screen by screen. Every page painted its own colours (207 hard-coded hex values across the `.tsx` files), there was one dark look, and the layout was a wide sidebar with pages that each re-invented headings, panels and metric tiles. The next sprints all need a place in the UI: citations must open a file at a line beside the answer (Sprint 18), the code graph needs a panel (Sprint 20), report mode needs an entry point (Sprint 21), and chat history needs a history panel later.

Sprint 17 builds the shell those features plug into, gives RIP a look of its own with real themes, and moves every existing screen onto it. The backend gained only three small read-only pieces the screens need.

Direction: [RIP Direction](../superpowers/specs/2026-11-28-rip-direction-design.md). Design: [UI Redesign](../superpowers/specs/2026-12-03-ui-redesign-design.md). Plan: [UI Redesign plan](../superpowers/plans/2026-12-03-ui-redesign.md).

## Architecture Changes

```
Before Sprint 17:
    Sidebar (240 px) + Header + StatusBar around each page
    Pages paint their own colours; one dark look
    Repository ("Search") page for repository statistics
    Every scan of the repository walks and hashes the whole tree
    Eval commands print their results only

After Sprint 17:
    AppShell   Rail: Chat, Editing, Dashboard, Projects · Settings at the bottom
               TopBar: project switcher (recent projects), backend and model status
               main + CodePanel (beside the screen, or maximized over it)
    theme/     colour and font tokens per theme in styles.css: Workbench dark
               (default) and light, Paper, Instrument, plus System; Tailwind's
               colours are the tokens only; a guard test fails on colour literals
    components/ui/   Badge, Button, CopyBlock, Field, KeyValueList, PageHeader,
                     Panel, Table
    features/code/   read-only Monaco (editor worker only, loaded lazily) over a
                     window of a file's lines, at a line; "Open in editor" (VS Code)
    Dashboard  absorbs the repository statistics, with a filter over recent projects
    Settings   themes, MCP connection commands, Accuracy (latest eval runs)
    Backend    GET /repository/index cached until the tree changes (refresh=true rescans)
               GET /system/eval-runs      latest saved eval run of each kind
               GET /system/mcp-connection commands that connect an MCP client
               eval commands save each run to .eval-runs/<kind>-<UTC time>.json
```

## Files Changed

116 files, 7,275 lines added and 1,135 removed against `main`.

| File | Action | Description |
|------|--------|-------------|
| `frontend/src/assets/styles.css`, `frontend/src/theme/` | Created / Modified | Tokens for four themes, theme resolution, token colours for Monaco |
| `frontend/tailwind.config.ts` | Modified | Colours are the tokens only; Tailwind's palette no longer compiles |
| `frontend/src/components/layout/` | Created / Deleted | `Rail`, `TopBar`, `ProjectSwitcher` replace `Sidebar`, `Header`, `StatusBar` |
| `frontend/src/components/ui/` | Created | The component kit |
| `frontend/src/features/code/` | Created | Code panel, Monaco view, file windows, Monaco themes, VS Code link |
| `frontend/src/features/{chat,editing,projects,dashboard,settings}/` | Modified | Every screen moved onto the shell and tokens |
| `frontend/src/features/repository/RepositoryPage.tsx` | Deleted | Folded into the Dashboard; `/repository` redirects |
| `frontend/src/stores/recentProjectsStore.ts`, `uiStore.ts`, `themeStore.ts` | Created / Modified | Recent projects (10, browser storage), code panel state, theme choice |
| `frontend/src/test/colourGuard.ts`, `themeTokens.ts` | Created | Hard-coded colour guard; contrast helpers |
| `backend/app/repository/service.py`, `api/routes/repository.py` | Modified | Scan cache by tree fingerprint |
| `backend/app/system/` | Created | Eval-run reader, MCP connection commands |
| `backend/eval/runs.py` | Created | Where and how eval commands save runs |
| `docs/architecture/frontend/overview.md`, `docs/api/README.md`, backend docs, roadmap | Modified | Shell, tokens, kit, code panel, guard; new endpoints; `.eval-runs/` |

## Vertical Slices

| Slice | Scope | Status |
|-------|-------|--------|
| 1 — Scan cache | Repository scans cached until a file's size or modified time changes; `refresh=true` forces a rescan | ✅ |
| 2 — Eval runs | Eval commands save runs to `.eval-runs/`; a strict reader serves the latest of each kind | ✅ |
| 3 — MCP commands | The exact `claude mcp add` command and `.mcp.json` lines for the active project | ✅ |
| 4 — Theme tokens | Four themes plus System, colours and fonts, WCAG AA for every text pair the screens use | ✅ |
| 5 — Component kit | Badge, Button, Field, Panel, Table and friends on tokens | ✅ |
| 6 — App shell | Icon rail and top bar; main and the code panel each scroll on their own | ✅ |
| 7 — Recent projects | Project switcher over the ten most recent projects, availability checked | ✅ |
| 8 — Code panel | Read-only Monaco at a line, more lines loaded while scrolling, maximize, "Open in editor" | ✅ |
| 9–13 — Screens | Chat, Editing, Projects, Dashboard, Settings on the shell; a file in a proposal or on the Dashboard opens the code panel | ✅ |
| 14 — Colour guard and docs | Guard test over every source file; docs and roadmap | ✅ |
| Polish | Selected code, danger badge, Tailwind palette, recents seed, rescan state, narrow tables, rail | ✅ |

## Validation Results

| Gate | Result | Notes |
|------|--------|-------|
| Ruff | ✅ All checks passed | — |
| MyPy | ✅ No issues (`app`, `eval`, 155 files) | — |
| Pytest | ✅ 978 passed, 2 skipped | The same two Windows skips as Sprint 16 |
| Frontend | ✅ typecheck, ESLint, build, 229 Vitest tests in 40 files | The build warns that the lazy Monaco chunk (3.7 MB) and the main chunk (556 kB) are over 500 kB |
| Contrast | ✅ Every listed text pair at WCAG AA (4.5:1) in all four themes | `frontend/src/theme/tokens.test.ts`, `monacoTheme.test.ts` |
| Colour guard | ✅ No colour literals in `.ts`/`.tsx` source | Was 207 hex values |
| CI | Not run yet | Runs when the pull request to `main` opens |

Checked by hand in the browser: themes, the shell, recent projects, the code panel (target line, syntax and bracket colours, selection, maximize and restore), the Dashboard, Projects beside the code panel, and Settings.

## Known Technical Debt

- **Not checked by hand:** "Open in editor" launching VS Code. Its link was checked (`vscode://file/<root>/<path>`), and an Editing proposal from qwen3:8b and a Dashboard file were checked opening the code panel, while recording the README demo.
- **A local model's proposal can be refused.** On the first try qwen3:8b copied a `search` text inexactly and RIP refused the proposal, as designed. The next try, with the files to change named, passed. This is older than Sprint 17; it was seen while recording the demo.
- **Monaco is large.** Its lazy chunk is 3.7 MB (950 kB gzipped); it loads only when the code panel first opens.
- **Selected code loses its syntax colours.** It is drawn in the foreground colour, because not every syntax colour keeps AA contrast on the selection.
- **Recent projects live in one browser's storage**, with no sync across tabs or browsers.
- **The Dashboard filter checks each recent project's folder**, up to about eleven requests when the screen opens.
- **HSL-to-hex conversion exists twice**, in the app (`theme/tokenColor.ts`) and in the test helpers (`test/themeTokens.ts`).

## Deferred Work

- **Chat history**, the history panel the Chat rail item will open, and saving chats to disk.
- **The Graph tab** in the code panel (Sprint 20) and **Report mode** (Sprint 21). Hidden until built.
- **The cross-project dashboard**, once per-project summaries are saved.
- **Sprint 18: line-level citations**, which open the code panel at the cited line ([roadmap](../roadmap/README.md)).

## Lessons Learned

- **Contrast must be tested for every pair a screen paints, not for a token list.** The first test covered six pairs; the final review found AA failures on tinted fills (the selected proposal, the switcher's active option, diff text in Workbench light). The test now lists each pair with where it is used.
- **Monaco brings its own palette.** Syntax colours, bracket-pair colours and the selection each had to be taken over from tokens. Monaco also strips characters such as `!` from a decoration's class name, which silently undid a Tailwind class; only a check in the browser caught it.
- **State that outlives a screen must live outside it.** A rescan could finish into the wrong project, a remount forgot a rescan still running, and the recent-projects list re-seeded itself on every load. Each passed its first tests.
- **Parallel work survived usage limits.** Tasks ran in separate worktrees, were integrated by cherry-pick, and every step was checkpointed in a ledger, so two usage-limit stops lost no work.

---

**Sprint 17 is now FROZEN.**
