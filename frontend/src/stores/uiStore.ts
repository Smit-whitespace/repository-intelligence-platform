import { create } from "zustand";

/** A file to show in the code panel, at a line when there is one. */
export type CodeTarget = {
  rootDirectory: string;
  /** Repository-relative POSIX path. */
  path: string;
  line: number | null;
};

/** Shell UI state. Not persisted: a reload starts with the code panel closed. */
type UiState = {
  codePanel: CodeTarget | null;
  codePanelMaximized: boolean;
  /** Counts every `openFile`, so opening the open file again reads it again. */
  codePanelOpenCount: number;
  openFile: (target: CodeTarget) => void;
  closeCodePanel: () => void;
  toggleCodePanelMaximized: () => void;
};

export const useUiStore = create<UiState>((set) => ({
  codePanel: null,
  codePanelMaximized: false,
  codePanelOpenCount: 0,
  openFile: (target) =>
    set((state) => ({ codePanel: target, codePanelOpenCount: state.codePanelOpenCount + 1 })),
  closeCodePanel: () => set({ codePanel: null, codePanelMaximized: false }),
  toggleCodePanelMaximized: () =>
    set((state) => ({ codePanelMaximized: !state.codePanelMaximized })),
}));
