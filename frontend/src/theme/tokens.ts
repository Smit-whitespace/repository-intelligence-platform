/**
 * The design tokens every theme defines in `src/assets/styles.css`.
 *
 * Each colour is the CSS variable `--color-<name>`, a bare HSL triplet such
 * as `220 14% 10%`, so Tailwind can add an alpha (`bg-accent/10`). Each font
 * is `--font-<name>`. `tailwind.config.ts` turns these colours into Tailwind
 * colour names; components use those classes and never name a colour.
 *
 * `tailwind.config.ts` imports this file outside Vite, so it must not use the
 * `@/` alias.
 */
export const COLOR_TOKENS = [
  "background",
  "foreground",
  "surface",
  "surface-raised",
  "muted",
  "muted-foreground",
  "border",
  "border-strong",
  "accent",
  "accent-foreground",
  "focus",
  "selection",
  "success",
  "warning",
  "danger",
  "diff-add",
  "diff-remove",
  "code-background",
] as const;

/** UI chrome, answer prose and code. Tailwind: `font-sans`, `font-prose`, `font-mono`. */
export const FONT_TOKENS = ["ui", "prose", "mono"] as const;
