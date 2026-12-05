import { useLayoutEffect } from "react";
import type { ReactNode } from "react";
import { DARK_THEMES, type ResolvedTheme } from "@/theme/resolveTheme";
import { useResolvedTheme } from "@/theme/useResolvedTheme";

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
  const theme = useResolvedTheme();

  // A layout effect, so a stored theme is applied before the first paint.
  useLayoutEffect(() => {
    applyTheme(theme);
  }, [theme]);

  return children;
}
