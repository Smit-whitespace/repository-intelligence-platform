import { create } from "zustand";
import { persist } from "zustand/middleware";
import { isThemeChoice, type ThemeChoice } from "@/theme/resolveTheme";

const DEFAULT_THEME: ThemeChoice = "workbench-dark";

type ThemeState = {
  theme: ThemeChoice;
  setTheme: (theme: ThemeChoice) => void;
};

/** The `theme` field of whatever storage held. */
function storedTheme(state: unknown): unknown {
  return typeof state === "object" && state !== null && "theme" in state
    ? state.theme
    : undefined;
}

/** Version 0 stored "light", "dark" or "system", from before themes had names. */
function migrateTheme(theme: unknown): ThemeChoice {
  switch (theme) {
    case "light":
      return "workbench-light";
    case "dark":
      return "workbench-dark";
    case "system":
      return "system";
    default:
      return DEFAULT_THEME;
  }
}

export const useThemeStore = create<ThemeState>()(
  persist(
    (set) => ({
      theme: DEFAULT_THEME,
      setTheme: (theme) => set({ theme }),
    }),
    {
      name: "rip-theme",
      version: 1,
      partialize: (state) => ({ theme: state.theme }),
      migrate: (persisted) => ({ theme: migrateTheme(storedTheme(persisted)) }),
      // Storage can hold anything, even at the current version (an edited
      // value, a theme a later build removed): keep only a known theme.
      merge: (persisted, current) => {
        const theme = storedTheme(persisted);
        return { ...current, theme: isThemeChoice(theme) ? theme : DEFAULT_THEME };
      },
    },
  ),
);
