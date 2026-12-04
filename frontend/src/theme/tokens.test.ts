import { readFileSync } from "node:fs";
import path from "node:path";
import { describe, expect, it } from "vitest";
import { THEME_CHOICES, type ResolvedTheme } from "./resolveTheme";
import { COLOR_TOKENS, FONT_TOKENS } from "./tokens";

const THEMES = THEME_CHOICES.filter(
  (choice): choice is ResolvedTheme => choice !== "system",
);

const CONTRAST_PAIRS = [
  ["foreground", "background"],
  ["foreground", "surface"],
  ["muted-foreground", "background"],
  ["muted-foreground", "surface"],
  ["accent-foreground", "accent"],
  ["danger", "background"],
] as const;

const HSL_TRIPLET = /^(\d+(?:\.\d+)?) (\d+(?:\.\d+)?)% (\d+(?:\.\d+)?)%$/;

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

function themeProperties(theme: ResolvedTheme): Map<string, string> {
  const properties = readThemeBlocks(stylesheet).get(theme);
  if (!properties) {
    throw new Error(`styles.css has no [data-theme="${theme}"] block`);
  }
  return properties;
}

function namesWithPrefix(properties: Map<string, string>, prefix: string): string[] {
  return [...properties.keys()]
    .filter((name) => name.startsWith(prefix))
    .map((name) => name.slice(prefix.length))
    .sort();
}

/** WCAG relative luminance of a bare HSL triplet such as `220 14% 10%`. */
function relativeLuminance(triplet: string): number {
  const match = HSL_TRIPLET.exec(triplet);
  if (!match) {
    throw new Error(`not a bare HSL triplet: "${triplet}"`);
  }
  const hue = Number(match[1]);
  const saturation = Number(match[2]) / 100;
  const lightness = Number(match[3]) / 100;

  const chroma = saturation * Math.min(lightness, 1 - lightness);
  const channel = (offset: number) => {
    const k = (offset + hue / 30) % 12;
    return lightness - chroma * Math.max(-1, Math.min(k - 3, 9 - k, 1));
  };
  const [red, green, blue] = [channel(0), channel(8), channel(4)].map((value) =>
    value <= 0.04045 ? value / 12.92 : ((value + 0.055) / 1.055) ** 2.4,
  );

  return 0.2126 * red + 0.7152 * green + 0.0722 * blue;
}

function contrastRatio(first: string, second: string): number {
  const [lighter, darker] = [relativeLuminance(first), relativeLuminance(second)].sort(
    (a, b) => b - a,
  );
  return (lighter + 0.05) / (darker + 0.05);
}

describe("theme tokens", () => {
  it("every theme defines every token", () => {
    for (const theme of THEMES) {
      const properties = themeProperties(theme);

      expect(namesWithPrefix(properties, "color-"), theme).toEqual(
        [...COLOR_TOKENS].sort(),
      );
      expect(namesWithPrefix(properties, "font-"), theme).toEqual([...FONT_TOKENS].sort());

      for (const name of COLOR_TOKENS) {
        expect(properties.get(`color-${name}`), `${theme} --color-${name}`).toMatch(
          HSL_TRIPLET,
        );
      }
    }
  });

  it("text meets WCAG AA", () => {
    const failures: string[] = [];

    for (const theme of THEMES) {
      const properties = themeProperties(theme);
      for (const [text, background] of CONTRAST_PAIRS) {
        const ratio = contrastRatio(
          properties.get(`color-${text}`) ?? "",
          properties.get(`color-${background}`) ?? "",
        );
        if (ratio < 4.5) {
          failures.push(`${theme}: ${text} on ${background} is ${ratio.toFixed(2)}:1`);
        }
      }
    }

    expect(failures).toEqual([]);
  });

  it("paper answers use a serif", () => {
    const prose = themeProperties("paper").get("font-prose");

    expect(prose).toMatch(/serif$/);
    expect(prose).not.toMatch(/sans-serif$/);
  });
});
