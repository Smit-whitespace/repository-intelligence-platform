import { useSyncExternalStore } from "react";
import { useThemeStore } from "@/stores/themeStore";
import { resolveTheme, type ResolvedTheme } from "./resolveTheme";

const SYSTEM_DARK_QUERY = "(prefers-color-scheme: dark)";

function subscribeToSystemScheme(onChange: () => void): () => void {
  const query = window.matchMedia?.(SYSTEM_DARK_QUERY);
  query?.addEventListener("change", onChange);
  return () => query?.removeEventListener("change", onChange);
}

function systemPrefersDark(): boolean {
  return window.matchMedia?.(SYSTEM_DARK_QUERY)?.matches ?? false;
}

/** The theme on screen: the user's choice, with "system" following the OS as it changes. */
export function useResolvedTheme(): ResolvedTheme {
  const choice = useThemeStore((state) => state.theme);
  const systemDark = useSyncExternalStore(subscribeToSystemScheme, systemPrefersDark);
  return resolveTheme(choice, systemDark);
}
