import { useLayoutEffect } from "react";
import type { ReactNode } from "react";
import { useThemeStore } from "@/stores/themeStore";
import { DARK_THEMES, resolveTheme, type ResolvedTheme } from "@/theme/resolveTheme";

const SYSTEM_DARK_QUERY = "(prefers-color-scheme: dark)";

type ThemeProviderProps = {
  children: ReactNode;
};

/** `data-theme` selects the token block in styles.css; `dark` drives Tailwind's `dark:`. */
function applyTheme(theme: ResolvedTheme) {
  const root = document.documentElement;
  root.dataset.theme = theme;
  root.classList.toggle("dark", DARK_THEMES.has(theme));
}

export function ThemeProvider({ children }: ThemeProviderProps) {
  const choice = useThemeStore((state) => state.theme);

  // A layout effect, so a stored theme is applied before the first paint.
  useLayoutEffect(() => {
    const systemDark = window.matchMedia?.(SYSTEM_DARK_QUERY);
    applyTheme(resolveTheme(choice, systemDark?.matches ?? false));

    if (choice !== "system" || !systemDark) {
      return;
    }

    const followSystem = (event: MediaQueryListEvent) => {
      applyTheme(resolveTheme(choice, event.matches));
    };
    systemDark.addEventListener("change", followSystem);
    return () => systemDark.removeEventListener("change", followSystem);
  }, [choice]);

  return children;
}
