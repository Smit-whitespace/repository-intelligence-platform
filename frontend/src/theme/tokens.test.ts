import { describe, expect, it } from "vitest";
import {
  contrastRatio,
  HSL_TRIPLET,
  RESOLVED_THEMES as THEMES,
  themeProperties,
} from "@/test/themeTokens";
import { COLOR_TOKENS, FONT_TOKENS } from "./tokens";

const CONTRAST_PAIRS = [
  ["foreground", "background"],
  ["foreground", "surface"],
  ["muted-foreground", "background"],
  ["muted-foreground", "surface"],
  ["accent-foreground", "accent"],
  ["danger", "background"],
] as const;

function namesWithPrefix(properties: Map<string, string>, prefix: string): string[] {
  return [...properties.keys()]
    .filter((name) => name.startsWith(prefix))
    .map((name) => name.slice(prefix.length))
    .sort();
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
