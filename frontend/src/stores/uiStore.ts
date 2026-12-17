import { create } from "zustand";
import { projectKey } from "./recentProjectsStore";

/** A file to show in the code panel, at a line when there is one. */
export type CodeTarget = {
  rootDirectory: string;
  /** Repository-relative POSIX path. */
  path: string;
  line: number | null;
  /** The last line of a range that starts at `line`; absent or null for one line. */
  endLine?: number | null;
};

/** Shell UI state. Not persisted: a reload starts with the code panel closed. */
type UiState = {
  codePanel: CodeTarget | null;
  codePanelMaximized: boolean;
  /** Counts every `openFile`, so opening the open file again reads it again. */
  codePanelOpenCount: number;
  openFile: (target: CodeTarget) => void;
  /** Reads the panel's file again if it is one of `paths` (repository-relative) under `rootDirectory`. */
  reloadIfShown: (rootDirectory: string, paths: string[]) => void;
  closeCodePanel: () => void;
  toggleCodePanelMaximized: () => void;
  /** Back from maximized to beside the screen; the file stays open. */
  restoreCodePanel: () => void;
};

/**
 * One spelling for a file in a repository: `\` and `/` alike, no leading
 * `./`, and the case rule of `projectKey` (Windows drive paths ignore case).
 */
function fileKey(rootDirectory: string, path: string): string {
  const root = projectKey(rootDirectory).replace(/\/$/, "");
  const relative = path.replace(/\\/g, "/").replace(/^(\.\/)+/, "").replace(/^\/+/, "");
  return projectKey(`${root}/${relative}`);
}

export const useUiStore = create<UiState>((set, get) => ({
  codePanel: null,
  codePanelMaximized: false,
  codePanelOpenCount: 0,
  openFile: (target) =>
    set((state) => ({ codePanel: target, codePanelOpenCount: state.codePanelOpenCount + 1 })),
  reloadIfShown: (rootDirectory, paths) => {
    const shown = get().codePanel;
    if (shown === null) return;
    const key = fileKey(shown.rootDirectory, shown.path);
    if (paths.some((path) => fileKey(rootDirectory, path) === key)) {
      get().openFile(shown);
    }
  },
  closeCodePanel: () => set({ codePanel: null, codePanelMaximized: false }),
  toggleCodePanelMaximized: () =>
    set((state) => ({ codePanelMaximized: !state.codePanelMaximized })),
  restoreCodePanel: () => set({ codePanelMaximized: false }),
}));
