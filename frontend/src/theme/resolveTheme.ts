/** What the user can pick. "system" follows the OS between Workbench light and dark. */
export const THEME_CHOICES = [
  "system",
  "workbench-light",
  "workbench-dark",
  "paper",
  "instrument",
] as const;

export type ThemeChoice = (typeof THEME_CHOICES)[number];

/** A theme with its own block of tokens in `styles.css`. */
export type ResolvedTheme = Exclude<ThemeChoice, "system">;

export const DARK_THEMES: ReadonlySet<ResolvedTheme> = new Set<ResolvedTheme>([
  "workbench-dark",
  "instrument",
]);

export function isThemeChoice(value: unknown): value is ThemeChoice {
  return (THEME_CHOICES as readonly unknown[]).includes(value);
}

export function resolveTheme(choice: ThemeChoice, systemDark: boolean): ResolvedTheme {
  if (choice !== "system") {
    return choice;
  }
  return systemDark ? "workbench-dark" : "workbench-light";
}
