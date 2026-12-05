/**
 * Test support: each theme's token values as written in styles.css, and
 * WCAG contrast. Tests only; the app reads tokens from computed styles.
 */
import { readFileSync } from "node:fs";
import path from "node:path";
import { THEME_CHOICES, type ResolvedTheme } from "@/theme/resolveTheme";

export const RESOLVED_THEMES = THEME_CHOICES.filter(
  (choice): choice is ResolvedTheme => choice !== "system",
);

export const HSL_TRIPLET = /^(\d+(?:\.\d+)?) (\d+(?:\.\d+)?)% (\d+(?:\.\d+)?)%$/;

const HEX = /^#?([0-9a-f]{2})([0-9a-f]{2})([0-9a-f]{2})$/i;

const stylesheet = readFileSync(
  path.join(import.meta.dirname, "../assets/styles.css"),
  "utf-8",
);

/** The custom properties of each `[data-theme="..."]` block, by theme. */
function readThemeBlocks(css: string): Map<string, Map<string, string>> {
  const withoutComments = css.replace(/\/\*[\s\S]*?\*\//g, "");
  const blocks = new Map<string, Map<string, string>>();

  for (const [, selector, body] of withoutComments.matchAll(/([^{}]*)\{([^{}]*)\}/g)) {
    for (const [, theme] of selector.matchAll(/\[data-theme="([^"]+)"\]/g)) {
      const properties = new Map<string, string>();
      for (const [, name, value] of body.matchAll(/--([\w-]+)\s*:\s*([^;]+);/g)) {
        properties.set(name, value.trim());
      }
      blocks.set(theme, properties);
    }
  }

  return blocks;
}

/** A theme's custom properties without the leading `--`, e.g. `color-accent`. */
export function themeProperties(theme: ResolvedTheme): Map<string, string> {
  const properties = readThemeBlocks(stylesheet).get(theme);
  if (!properties) {
    throw new Error(`styles.css has no [data-theme="${theme}"] block`);
  }
  return properties;
}

/** sRGB channels in 0..1 of a bare HSL triplet (`220 14% 10%`) or a six-digit hex colour, with or without its `#`. */
function channels(color: string): number[] {
  const hex = HEX.exec(color);
  if (hex) {
    return hex.slice(1).map((pair) => parseInt(pair, 16) / 255);
  }
  const match = HSL_TRIPLET.exec(color);
  if (!match) {
    throw new Error(`not a bare HSL triplet or a hex colour: "${color}"`);
  }
  const hue = Number(match[1]);
  const saturation = Number(match[2]) / 100;
  const lightness = Number(match[3]) / 100;

  const chroma = saturation * Math.min(lightness, 1 - lightness);
  const channel = (offset: number) => {
    const k = (offset + hue / 30) % 12;
    return lightness - chroma * Math.max(-1, Math.min(k - 3, 9 - k, 1));
  };
  return [channel(0), channel(8), channel(4)];
}

/**
 * `top` at `alpha` (0..1) over the opaque `bottom`, as a six-digit hex
 * colour: what the browser paints for a Tailwind tint such as
 * `bg-accent/10` on its parent's background.
 */
export function blend(top: string, alpha: number, bottom: string): string {
  const under = channels(bottom);
  return channels(top)
    .map((value, index) => value * alpha + under[index] * (1 - alpha))
    .map((value) =>
      Math.round(value * 255)
        .toString(16)
        .padStart(2, "0"),
    )
    .join("");
}

/** WCAG relative luminance. */
function relativeLuminance(color: string): number {
  const [red, green, blue] = channels(color).map((value) =>
    value <= 0.04045 ? value / 12.92 : ((value + 0.055) / 1.055) ** 2.4,
  );
  return 0.2126 * red + 0.7152 * green + 0.0722 * blue;
}

/** WCAG contrast ratio of two colours, each a bare HSL triplet or hex. */
export function contrastRatio(first: string, second: string): number {
  const [lighter, darker] = [relativeLuminance(first), relativeLuminance(second)].sort(
    (a, b) => b - a,
  );
  return (lighter + 0.05) / (darker + 0.05);
}
