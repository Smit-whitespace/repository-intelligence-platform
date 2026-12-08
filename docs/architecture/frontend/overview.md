# Frontend Architecture

> **Status:** Complete
> **Sprint Introduced:** Sprint 4
> **Last Updated:** Sprint 17
> **Reading Time:** 3 minutes
> **Audience:** Frontend contributors
> **Prerequisites:** [System Overview](../system-overview.md)
> **Previous Reading:** [Storage](../backend/storage.md)

---

## Executive Summary

The frontend provides the user-facing interface for Repository Intelligence Platform. It owns presentation only — no repository understanding, indexing, or retrieval runs in the browser. All domain logic executes on the backend.

---

## Shell

`components/layout/AppShell.tsx` is an icon rail on the left, a top bar, and the page. The code panel opens beside the page when a file is chosen.

- **Rail** (`Rail.tsx`): Chat, Editing, Dashboard and Projects, with Settings at the bottom. Each icon has a label and tooltip.
- **Top bar** (`TopBar.tsx`): the logo, the project switcher (`ProjectSwitcher.tsx`, shown only when signed in) and the backend connection state. The switcher lists recent projects (up to 10, kept in the browser by `recentProjectsStore`) and opens another one; opening a recent project (here or on the Projects screen) goes through `openRecentProject`. When the stored list is empty but a project is active, as after an upgrade from before the list existed, the list starts with the active project.
- **Routes** (`app/router/router.tsx`): `/dashboard`, `/projects`, `/chat`, `/editing`, `/settings`. `/repository` redirects to `/dashboard`, which absorbed the old repository statistics page.
- **Scrolling:** `main` scrolls on its own and outlives the screens in it, so a change of path returns it to the top (a new query on the same screen keeps the position). A change of path also restores a maximized code panel, so the new screen is in view.
- **Toasts** (`app/providers/AppToaster.tsx`): sonner with its own styles off, drawn with the theme's tokens; its light or dark mode follows the resolved theme (`useResolvedTheme`).

## Tokens and themes

Colours and fonts are tokens: CSS variables per theme in `src/assets/styles.css`, listed in `src/theme/tokens.ts` (`COLOR_TOKENS`, `FONT_TOKENS`). Each colour is a bare HSL triplet (`--color-accent`), so Tailwind can add an alpha (`bg-accent/10`). `tailwind.config.ts` turns the list into colour names (`bg-surface`, `text-muted-foreground`, `border-border`) and the font names (`font-sans`, `font-prose`, `font-mono`). Components use these classes and never name a colour.

Four themes each define every token, fonts included: Workbench dark (also `:root`, so the first paint before React runs uses it), Workbench light, Paper (light only) and Instrument (dark only). A fifth choice, System, follows the operating system between Workbench light and dark. `ThemeProvider` sets `data-theme` on `<html>` from `useResolvedTheme` (`src/theme/useResolvedTheme.ts`, which also follows the operating system for System); the choice is saved in the browser (`themeStore`) and picked in Settings. Fonts are system stacks: no web fonts, no downloads. There are no gradients, chat bubbles or card grids.

Text meets WCAG AA (4.5:1) in every theme. `src/theme/tokens.test.ts` checks the pairs the screens use, blending each Tailwind tint (`bg-accent/10`) over what lies under it. Selected rows (the selected proposal, the switcher's active project) are marked with the raised surface and an accent bar, as in the rail. Selected text, in the app and in the code panel, is the accent with `accent-foreground` on it (there is no separate selection colour); `npm run test:rendered` opens a page of the code panel states in Chrome and checks that the selection, the cited lines' bar and the diff signs stand apart by their drawn pixels. Diff lines keep the foreground colour on their tints.

## Component kit

`components/ui/` holds the shared parts, built only from token classes: `Button`, `Badge`, `Panel`, `Table`, `Field`, `KeyValueList`, `CopyBlock` and `PageHeader`. `components/common/` holds loading, empty, error and sign-in states. Screens use the kit instead of styling their own.

## Code panel

`features/code/CodePanel.tsx` shows a file read-only in Monaco, a window of lines at a time (`fileWindow.ts`), loading more as you scroll to an edge. Monaco loads lazily, in its own chunk, the first time a file is shown. Only the editor worker is configured; the TypeScript, JSON, CSS and HTML language services are left out, and colouring comes from Monaco's own grammars. Monaco's themes are built in `monacoTheme.ts` from the current theme's CSS tokens, which `monacoSetup.ts` reads from computed styles at run time and re-applies when `data-theme` changes, so the editor follows the theme with no colours of its own. The target line is marked with the raised surface and an accent bar beside its number. The panel reads its file when it opens, and again after an Apply or Rollback in Editing that changes it. "Open in editor" is a plain `vscode://file/<absolute path>:<line>` link; RIP starts no program. Files chosen on the Dashboard and changed files in Editing open here.

## Hard-coded colour guard

`src/test/colourGuard.ts` finds hex colours, `rgb(`, `rgba(`, `hsl(` and `hsla(` without `var(`, Tailwind arbitrary colour classes (`bg-[#0A0F1E]`) and `bg-gradient-*` classes. `colourGuard.test.ts` runs it over every `src/**/*.{ts,tsx}` except tests and `src/test/`, and fails with `file:line match` for each hit. To add a colour, add a token (in `tokens.ts` and in every theme block in `styles.css`) instead.

---

## Technology Stack

| Layer | Technology |
|-------|-----------|
| Framework | React + TypeScript |
| Build | Vite |
| State | Zustand |
| Server State | TanStack Query |
| Editor | Monaco Editor |
| API | Fetch / HTTP |

---

## Responsibilities

- User interaction and presentation
- Project management UI (open, recent projects, switch)
- Chat interface (query, response, streaming)
- Dashboard (backend, provider, models, version, the selected project's root and index state, repository statistics, project filter)
- Settings (themes, models, MCP commands, accuracy)
- Diff visualization
- Code editing
- API communication
- Client-side state management

---

## Ownership Boundaries

| Owned | Not Owned |
|-------|-----------|
| UI rendering | Repository scanning |
| User input handling | Metadata extraction |
| Client state | Semantic indexing |
| API communication | Embedding generation |
| Editor integration | Vector search |
| — | Repository modification |

---

## Architecture

```mermaid
graph LR
    FE["Frontend (React)"] --> API["Backend API (FastAPI)"]
    FE --> MS["Monaco Editor"]
    FE --> ZS["Zustand (Client State)"]
    FE --> TQ["TanStack Query (Server State)"]
```

---

## Key Files

| Area | Technology |
|------|-----------|
| UI Framework | React + TypeScript |
| Build Tool | Vite |
| State Management | Zustand |
| Server State | TanStack Query |
| Editor | Monaco Editor |

## Key Concerns

- **Offline awareness:** The frontend should handle backend unavailability gracefully (show cached state, retry).
- **Streaming support:** Chat responses should render incrementally as SSE events arrive.
- **Editor integration:** Monaco Editor provides code display and editing. Changes submitted to the backend for application.

---

## Invariants

> [!IMPORTANT]

1. **No domain logic in the frontend.** The frontend renders, requests, and displays — it never processes repository data.
2. **All business operations go through the API.** Direct filesystem access from the browser is not permitted.
3. **The frontend is a consumer of the API contract.** API changes must be backward-compatible or versioned.

---

## Extension Points

- New UI features: add React components that consume existing API endpoints
- New API integrations: add TanStack Query hooks for new endpoints

---

## Related Documents

| Document | Link |
|----------|------|
| System Overview | [../system-overview.md](../system-overview.md) |
| API Reference | [../../api/](../../api/) |
