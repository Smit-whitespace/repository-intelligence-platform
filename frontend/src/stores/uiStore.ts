import { create } from "zustand";

// Shell UI state. Empty until the code panel (Task 8) adds its state.
type UiState = Record<string, never>;

export const useUiStore = create<UiState>(() => ({}));
