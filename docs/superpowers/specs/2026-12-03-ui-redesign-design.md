# Sprint 17 — UI Redesign: Design

> **Status:** Revised after a builder check; awaiting the owner's approval (2026-12-03)
> **Date:** 2026-12-03
> **Sprint:** 17 (sprint order approved by the owner on 2026-12-03: 17 UI redesign, 18 line-level citations, 19 model-based review, 20 code graph, 21 report mode)
> **Direction:** [RIP Direction](2026-11-28-rip-direction-design.md)
> **Mockups the owner saw:** design canvas, Option 2 (Dashboard in the rail) chosen

## Intent

RIP's UI was built screen by screen. Every page paints its own colours (207 hard-coded hex values across the `.tsx` files), there is one dark look, and the layout is a wide sidebar with pages that each re-invent headings, panels and metric tiles. It works, but it looks like many AI apps and it has no room for what comes next.

The next four sprints all need a place in the UI:

- **Sprint 18** citations must open a file at a line, next to the answer.
- **Sprint 20** code graph needs a panel beside the chat.
- **Sprint 21** report mode needs its own entry point.
- **Later**, chat history and saved summaries need a history panel and a cross-project dashboard.

Sprint 17 builds the shell those features plug into, gives RIP a look of its own with real themes, and moves every existing screen onto it. It adds no backend features beyond three small read-only pieces the screens need: a cached repository scan for the Dashboard, the latest eval results, and the MCP connection commands (see Dashboard and Settings).

## Goals

- A new app shell: icon rail on the left, top bar with project switcher, main area, and a right code panel.
- Four theme choices in Settings: Workbench (light and dark), Paper (light only), Instrument (dark only), plus "System", which follows the OS between Workbench light and dark. Workbench dark is the default.
- Themes set fonts as well as colours.
- Every existing screen moved onto the shell and the theme tokens: Chat, Editing, Projects, Dashboard, Settings.
- The old Repository ("Search") statistics page folded into the Dashboard.
- A code panel that shows a file in Monaco at a given line, so Sprint 18 only has to supply the link.
- A guard in the frontend checks that fails when a component hard-codes a colour.

## Non-goals

- Chat history, saving chats to disk, the history panel. The Chat rail icon will open it later; Sprint 17 only leaves room.
- The Graph tab in the code panel, and Report mode. Hidden until built; the structure leaves room.
- The cross-project ("general") dashboard view. Hidden until saved summaries exist.
- Citations themselves (Sprint 18). Sprint 17 builds the panel they open into, not the links.
- Editing files in Monaco. The panel is read-only.
- Voice, mobile layouts.

## Anti-goals

It is a failure, even if it works, if RIP looks like a generic AI app:

- no gradients;
- no chat bubbles: answers read as documents, questions as plain prompts;
- no card grids: statistics are tables, lists and rows, not tiles in a grid;
- no decorative glow, purple-to-blue accents, or emoji in the chrome.

It is also a failure if a theme is only a colour swap: each theme must feel deliberate, including type.

## Constraints

- **No new dependencies**, unless one widget justifies it in the plan, stated with its reason. Already present and usable: Tailwind 3, `class-variance-authority`, `clsx`, `tailwind-merge`, `lucide-react`, `zustand` (with `persist`), React Router 7, TanStack Query, `monaco-editor` (listed in `package.json`, not imported anywhere yet).
- **No downloads at runtime and no web fonts fetched from a CDN.** RIP is local-first. Fonts come from system stacks (see Themes); `Geist` is named in today's stacks but never loaded, so it only works where the user has it installed.
- `tailwind.config.ts` already maps colour names to `hsl(var(--...))`; the redesign extends that mapping rather than replacing Tailwind.
- The 32 existing frontend tests must keep passing or be updated with the screen they test; `tsc`, `eslint` and `vitest` stay clean.
- Sign-in (`SignIn.tsx`, the code exchange before first render) must keep working unchanged.
- Monaco under Vite needs its web workers configured. Only the editor worker is required (read-only, syntax colouring); the language workers (TS, JSON, CSS, HTML) are not needed and should be left out to keep the bundle small.

## Approaches

Three ways were considered.

- **A. Tokens first, then kit, shell, and screens one at a time (chosen).** Define each theme as CSS variables, map Tailwind to them, build a small component kit with `cva`, build the new shell, then move screens one by one, and finally add a guard against hard-coded colours. Each step ships working software; the guard comes last so it does not block the migration.
- **B. New shell first, restyle later.** Fastest to show the new layout, but every screen would be touched twice: once to fit the shell, again for themes. The hard-coded colours would survive longer.
- **C. Rewrite all screens at once on a fresh shell.** Cleanest result, but one large change with no working midpoint, and the hardest to review.

The owner picked **A** on 2026-12-03.

## Decisions (the owner's)

### Layout

```
┌──┬──────────────────────────────────────────────────────────────┐
│  │  [ project-name ▾ ]                             status · model│  top bar
│ C├───────────────────────────────────┬──────────────────────────┤
│ E│                                   │ src/app/main.tsx    [⤢][×]│
│ D│   main area (current screen)      │  12 │ import ...           │
│ P│                                   │  13 │ ...                  │
│  │                                   │      [Open in editor]     │
│ S│                                   │                           │
└──┴───────────────────────────────────┴──────────────────────────┘
 rail: Chat, Editing, Dashboard, Projects · Settings at the bottom
```

- **Icon rail** on the left: Chat, Editing, Dashboard, Projects, Settings. Replaces the 240 px sidebar.
- **Top bar** with a project switcher. It shows the active project and opens the project loader (the Projects screen's open-project flow).
- **Right code panel** showing a file in Monaco, read-only. It can be closed and maximized (maximized: it takes the main area; the rail and top bar stay). It later gains a Graph tab. Citations (Sprint 18) will open it at a line. It has an **"Open in editor"** button, which is a `vscode://file/<absolute path>:<line>` link (owner's answer, 2026-12-03). It needs no backend work and opens in VS Code or Cursor; a setting to choose another editor can come later. RIP never starts programs on the user's machine for this.
- **Hidden until built:** the history panel (opened from the Chat icon, collapsed by default, overlaying the chat when the code panel is open), the Graph tab, Report mode. The shell leaves a slot for each but shows nothing for them.

### Dashboard

- Its own rail item.
- A **project filter** over recently opened projects: about 10, most recent first, each removable, kept in browser storage the way `projectStore.ts` keeps the active project. A project whose folder no longer exists is marked as missing and is not scanned.
- Shows the selected project's statistics: today's Dashboard facts plus everything the Repository ("Search") page shows now (languages, largest files, recently changed files, totals). The Repository page and its route go away.
- Today `/repository/index` (and `/repository/summary`) rescan the folder on every call. The Dashboard caches the result until the code changes.
- The general view across projects stays hidden until saved summaries exist.

### Themes

| Theme | Modes | Character |
|---|---|---|
| Workbench | light and dark (dark is the app default) | neutral, tool-like; sans-serif UI, monospace code |
| Paper | light only | warm off-white; answers set in a serif |
| Instrument | dark only | navy with a teal signal colour |
| System | — | follows the OS between Workbench light and dark |

Themes are chosen in Settings and set fonts as well as colours.

### Settings

Shows only sections that have data now: **models**, **MCP**, **theme**, and **accuracy numbers from eval runs**. Nothing is shown as "coming soon".

Where the MCP and accuracy sections get their data (owner's answer, 2026-12-03: a small read-only backend change):

- **Accuracy.** The eval commands (`python -m eval`, `python -m eval.answers`, `python -m eval.review`) save their JSON to `.eval-runs/` at the repository root by default; `--json` still overrides the location. `.eval-runs/` stays uncommitted. A read-only endpoint returns the latest run of each eval type with its date, and Settings shows those scores. With no runs yet, the section says how to run one instead of showing empty numbers.
- **MCP.** Settings shows how to connect an agent to the active project: the exact `claude mcp add ...` command and the `.mcp.json` lines, each with a copy button, in the forms the [MCP Server guide](../../architecture/backend/mcp-server.md) gives. The backend supplies the paths it knows (its Python executable and backend folder) through a read-only endpoint, so the commands are right for the user's machine. It does not report whether a server is running.

### Order of work (approach A)

1. Theme tokens: CSS variables per theme, Tailwind mapped to them.
2. A small component kit in `components/ui` using `cva`.
3. The new app shell.
4. Screens moved one at a time: Chat, Editing, Projects, Dashboard, Settings.
5. A guard that fails on hard-coded colours.

## How it works today (for the builder)

- `src/assets/styles.css` defines one set of HSL variables, identical in `:root` and `.dark`; `body`, `::selection`, the focus ring and scrollbars use literal colours.
- `ThemeProvider.tsx` only toggles the `dark` class from `themeStore` (`light | dark | system`, persisted as `rip-theme`).
- `AppShell.tsx` is a grid of `Sidebar`, `Header`, `main`, `StatusBar`, and renders `SignIn` instead of the outlet when there is no token.
- Routes: `/dashboard` (index), `/projects`, `/repository`, `/chat`, `/editing`, `/settings`.
- `components/ui` holds only `Button.tsx`; `components/common` holds empty, loading, error and sign-in states.
- File contents are available from `GET /workspace/file` (path, `start_line`, `end_line`), which the code panel uses.
- Eval runs write JSON only where the `--json` flag points (`python -m eval`, `python -m eval.answers`, `python -m eval.review`); no API serves them.
- The MCP server is started with `python -m app.mcp_server --root <repo>`; no API reports MCP state.

## Calls made while writing this up (not the owner's; open to correction)

- **The status bar goes.** Backend status and active model move to the right end of the top bar, as the layout sketch shows.
- **What opens the code panel in Sprint 17.** File names in the Dashboard's "largest" and "recently changed" lists, and file names in Editing's proposal diffs. Without these the panel would be unreachable until Sprint 18.
- **Large files.** `GET /workspace/file` returns at most 2,000 lines per call. The panel loads a window of up to 2,000 lines around the target line (from the top when there is none) and says when the file goes on beyond it; scrolling past the window loads the next one.
- **Dashboard filter and the active project.** Picking a project in the Dashboard filter changes only what the Dashboard shows; the active project for Chat, Editing and the code panel changes only through the top-bar switcher. A project joins the recent list when it is opened through the switcher or the Projects screen. The Projects screen stays as the place to open a new folder and manage the recent list; the switcher opens it.
- **Missing folders.** A recent project counts as missing when `GET /projects/info` for it fails with a not-found error; it is then marked, not scanned, and can be removed.
- **Caching the statistics.** The cache lives in the backend, in the repository service, keyed by root. A cheap fingerprint of the tree (paths, sizes and modification times, without reading file contents) decides whether the cached scan still stands. The frontend keeps TanStack Query's copy until the backend reports a new fingerprint, and offers a "Rescan" action. This is the one backend change Sprint 17 needs for the Dashboard.

## Left to the builder

- Exact palette values, type scale, spacing and radius per theme, within the anti-goals and with readable contrast (WCAG AA for text).
- Token names, as long as Tailwind classes use them and no component names a colour.
- How the theme is applied to the document (classes or a `data-theme` attribute) and how the stored `rip-theme` value migrates.
- Which kit components to build, beyond what the moved screens need.
- Monaco themes per app theme, derived from the tokens.
- The form of the hard-coded-colour guard (a test or a lint rule), as long as it runs in the existing frontend checks and fails on hex, `rgb()`/`hsl()` literals and arbitrary Tailwind colour values in components.
- Rail icons (from `lucide-react`), tooltips and keyboard access.
