# Frontend Architecture

> **Status:** Complete
> **Sprint Introduced:** Sprint 4
> **Last Updated:** Sprint 20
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

- **Rail** (`Rail.tsx`): Chat, Editing, Review, Dashboard and Projects, with Settings at the bottom. Each icon has a label and tooltip.
- **Top bar** (`TopBar.tsx`): the logo, the project switcher (`ProjectSwitcher.tsx`, shown only when signed in) and the backend connection state. The switcher lists recent projects (up to 10, kept in the browser by `recentProjectsStore`) and opens another one; opening a recent project (here or on the Projects screen) goes through `openRecentProject`. When the stored list is empty but a project is active, as after an upgrade from before the list existed, the list starts with the active project.
- **Routes** (`app/router/router.tsx`): `/dashboard`, `/projects`, `/chat`, `/editing`, `/review`, `/settings`. `/repository` redirects to `/dashboard`, which absorbed the old repository statistics page.
- **Scrolling:** `main` scrolls on its own and outlives the screens in it, so a change of path returns it to the top (a new query on the same screen keeps the position). A change of path also restores a maximized code panel, so the new screen is in view.
- **Toasts** (`app/providers/AppToaster.tsx`): sonner with its own styles off, drawn with the theme's tokens; its light or dark mode follows the resolved theme (`useResolvedTheme`).

## Tokens and themes

Colours and fonts are tokens: CSS variables per theme in `src/assets/styles.css`, listed in `src/theme/tokens.ts` (`COLOR_TOKENS`, `FONT_TOKENS`). Each colour is a bare HSL triplet (`--color-accent`), so Tailwind can add an alpha (`bg-accent/10`). `tailwind.config.ts` turns the list into colour names (`bg-surface`, `text-muted-foreground`, `border-border`) and the font names (`font-sans`, `font-prose`, `font-mono`). Components use these classes and never name a colour.

Four themes each define every token, fonts included: Workbench dark (also `:root`, so the first paint before React runs uses it), Workbench light, Paper (light only) and Instrument (dark only). A fifth choice, System, follows the operating system between Workbench light and dark. `ThemeProvider` sets `data-theme` on `<html>` from `useResolvedTheme` (`src/theme/useResolvedTheme.ts`, which also follows the operating system for System); the choice is saved in the browser (`themeStore`) and picked in Settings. Fonts are system stacks: no web fonts, no downloads. There are no gradients, chat bubbles or card grids.

Text meets WCAG AA (4.5:1) in every theme. `src/theme/tokens.test.ts` checks the pairs the screens use, blending each Tailwind tint (`bg-accent/10`) over what lies under it. Selected rows (the selected proposal, the switcher's active project) are marked with the raised surface and an accent bar, as in the rail. Selected text, in the app and in the code panel, is the accent with `accent-foreground` on it (there is no separate selection colour); `npm run test:rendered` opens a page of the code panel states in Chrome and checks that the selection, the cited lines' bar and the diff signs stand apart by their drawn pixels. Diff lines keep the foreground colour on their tints.

## Component kit

`components/ui/` holds the shared parts, built only from token classes: `Button`, `Badge`, `Panel`, `Table`, `Field`, `KeyValueList`, `CopyBlock` and `PageHeader`. `components/common/` holds loading, empty, error and sign-in states. Screens use the kit instead of styling their own.

## Code panel

`features/code/CodePanel.tsx` shows a file read-only in Monaco, a window of lines at a time (`fileWindow.ts`), loading more as you scroll to an edge. Monaco loads lazily, in its own chunk, the first time a file is shown. Only the editor worker is configured; the TypeScript, JSON, CSS and HTML language services are left out, and colouring comes from Monaco's own grammars. Monaco's themes are built in `monacoTheme.ts` from the current theme's CSS tokens, which `monacoSetup.ts` reads from computed styles at run time and re-applies when `data-theme` changes, so the editor follows the theme with no colours of its own. The target is marked with the raised surface and an accent bar beside the line numbers; a target can be a range (`CodeTarget.endLine`, from the cited lines of an answer), and then the whole range is marked, with the view centred on its first line. The bar is the cue, because the raised surface alone is only 1.13 to 1.28:1 against the code. Monaco's grey highlight of other copies of the word under the cursor is off, since it painted over the selection's own colours; other occurrences of selected text use the accent at 30%. The panel reads its file when it opens, and again after an Apply or Rollback in Editing that changes it. "Open in editor" is a plain `vscode://file/<absolute path>:<line>` link; RIP starts no program. Files chosen on the Dashboard and changed files in Editing open here.

The panel has two tabs, **Code** and **Graph** (`uiStore.codePanelTab`); every `openFile` shows the Code tab. The code stays mounted and keeps its size behind the graph, so its scroll position and loaded lines are kept.

**Graph tab** (`GraphView.tsx`): what uses the file and what it uses, from `GET /workspace/graph` (`useFileGraph`).

- **"Used by N places"** counts every line listed outside tests. Test files are folded below it and not counted. A line number opens that file at that line. **"Uses N project files"** lists each file with the names used and the lines where they begin. A file that is imported without a known use of its definitions, such as a barrel or an `__init__.py`, is listed and counted too, marked "only imports it" or "only imported". Test files are folded here too: a call to a base class can reach a fake in the tests.
- **The "Show" picker** narrows both lists to one function or class. The choice survives a look at the code and ends with the file. If an edit removed the name, the error offers "Show whole file".
- **Nothing says that there are no uses.** An empty list reads "No use found. That does not mean there is none.", or names the framework decorator that calls the code. The backend's note that the list may be incomplete always shows with the lists. A file not read, or not all of it, lists cut at 200 places ("at least N") and files or imports not followed are each named.
- **While the backend still reads the project,** the tab shows what is known with "Reading the project: N files to go." and asks again every 2 seconds. It stops when the backend has finished (`reading` is false), after an error, and when the tab is not shown. RIP may stop before it has read every file (a project over the file limit, or a reading that failed); the tab then says that uses in the other files are missing.
- **An answer from before the last edit** (`outdated`: reading the files again is not done yet, or failed) says so, with a "Look again" button. The tab does not ask again by itself.
- **Loading, errors and progress** are announced by one status line. After "Try again", "Look again" or "Show whole file" the focus waits at the graph, as those buttons go away.

## Review

`features/review/ReviewPage.tsx` runs `GET /review/staged/stream` ([API](../../api/README.md#review)) with `createSseClient`. `checks` shows the pattern findings at once; `impact` shows the places the change may have broken (`Impact.tsx`), or why there is no list; `progress` goes to a polite live region; `opinion` ends the stream. The page keeps its result in component state only: leaving it closes the stream, and choosing another project stops and forgets the review. A citation is the chat's `RangeButton`, merged per file as `rip review --ask-model` prints it; a label in `changed_in_working_copy` carries the "changed" mark, an excerpt with a `null` path says "path hidden" and one of only removed lines has no button. "Show change" prints an excerpt's lines with their `+` and `-` marks in the diff tints. A line without a usable citation gets the chat's unverified mark. The model's text is plain text with backticked code, never HTML.

## Chat citations

The `citations` event of the chat stream ([Chat](../backend/chat.md#citations)) turns an answer's labels into buttons. The pieces: `features/chat/citations.ts` (the label grammar, which mirrors the backend's and runs the same test cases, plus marking unverified claims and copying), `CitationMarks.tsx` (`RangeButton`, the unverified mark) and `MarkdownMessage.tsx`, which places them. `chatStore` keeps each answer's `citations` and the project it was asked in, so a citation opens a file in that project even if another is active later.

- **A citation is a small button** showing the file name and first line (`service.py:49`). Its tooltip and accessible name give the full path and line range. Clicking it opens the code panel at the first line with the whole range marked.
- **A stale citation** still opens the file. It is marked "changed", and its tooltip says the lines no longer match the file. **An unknown label** is not a button.
- **An unverified claim** is marked with the word "unverified" and an icon, not by colour alone. Its tooltip gives the reason in plain words.
- **While the answer streams,** labels are muted text; they become buttons when the `citations` event arrives. If the answer was stopped or failed, they stay muted and a line says the citations were not checked. If the stream ended normally but no citations came, the line says they could not be checked.
- **A summary line** such as "2 of 3 claims cite code" sits under the answer. An answer with no claims shows none.
- **When fewer than half the claims are cited,** the answer also lists the files and line ranges the model was shown, each a button (the owner's decision, 2026-12-08).
- **Copying an answer** replaces labels with `(path:start-end)`.
- **Settings → Accuracy** also shows claims cited and claims per answer for answers runs, and the share of cited claims the code does not support (with the checks behind it) for citations runs.

## Rendered checks

Token tests cannot see a selection hidden under another highlight, or one that is drawn but nearly the colour of the code. `npm run test:rendered` (Playwright, in `frontend/rendered/`) opens `rendered.html`, a small page kept out of the production build (`src/rendered/states.tsx`), in each of the four themes using the Chrome that is already installed (no browser download; if Chrome is missing, install Google Chrome, and do not run `playwright install`). The page shows the real `MonacoView` and `DiffView`: plain code, cited lines, a selection, an added line and a removed line, and a selection over each. The checks take the most common colour of a small area of a screenshot and measure contrast: the selection and the cited lines' bar must be at least 3:1 against what is beside them, selected text 4.5:1, and the diff lines must keep their `+` and `-`. Find highlights, the caret, bracket matching and scrolling are checked the same way. The lowest margins are 3.35:1 and 3.46:1 against 3:1 needed. The Graph tab's states are drawn at the panel's least width, 360 px: their text must read, nothing may scroll sideways, and no part of the hidden code may show through. No reference screenshots are kept, because fonts differ between Windows and the CI machine. The checks run as their own CI step, `Rendered checks`.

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
- Chat interface (query, response, streaming, citations that open the code panel)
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
