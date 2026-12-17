import { describe, expect, it } from "vitest";
import {
  blend,
  contrastRatio,
  HSL_TRIPLET,
  RESOLVED_THEMES as THEMES,
  themeProperties,
} from "@/test/themeTokens";
import { COLOR_TOKENS, FONT_TOKENS } from "./tokens";

/**
 * Text, and what it is painted on, as the screens use them. The background
 * is a token, or a Tailwind tint (`accent/10`) followed by what lies under
 * it, top first: `"accent/10 surface"` is a 10% accent tint on a panel.
 */
const CONTRAST_PAIRS = [
  ["foreground", "background"],
  ["foreground", "surface"],
  ["muted-foreground", "background"],
  ["muted-foreground", "surface"],
  ["accent-foreground", "accent"],
  ["danger", "background"],
  // Status colours as text in panels.
  ["accent", "surface"],
  ["success", "surface"],
  ["warning", "surface"],
  ["danger", "surface"],
  // Chat: the error line, on its own tint on the page.
  ["danger", "danger/10 background"],
  // Rail: the active item's icon on its tint.
  ["foreground", "accent/10 surface"],
  // Badge tones, each on its own tint, in panels and tables. The neutral
  // tone is opaque, so it is the same pair everywhere.
  ["muted-foreground", "muted"],
  ["accent", "accent/10 surface"],
  ["success", "success/10 surface"],
  ["warning", "warning/10 surface"],
  ["danger", "danger/10 surface"],
  // The raised surface: the selected proposal in Editing (its text and
  // status badge), the project switcher's list (its text, the active
  // option, "Missing"), toasts (text, and each status colour for the
  // icon), and the code panel's target line (every syntax colour, see
  // monacoTheme.ts).
  ["foreground", "surface-raised"],
  ["muted-foreground", "surface-raised"],
  ["accent", "surface-raised"],
  ["success", "surface-raised"],
  ["warning", "surface-raised"],
  ["danger", "surface-raised"],
  ["accent", "accent/10 surface-raised"],
  ["success", "success/10 surface-raised"],
  ["warning", "warning/10 surface-raised"],
  ["danger", "danger/10 surface-raised"],
  // The project switcher: an option under the pointer or keyboard focus.
  ["foreground", "muted"],
  // Editing: diffs on the code background. Added and removed lines keep
  // the foreground colour on their tints.
  ["foreground", "code-background"],
  ["muted-foreground", "code-background"],
  ["accent", "code-background"],
  ["foreground", "diff-add/20 code-background"],
  ["foreground", "diff-remove/20 code-background"],
] as const;

/** The colour a background spec paints, as `contrastRatio` takes it. */
function paint(properties: Map<string, string>, background: string): string {
  const [top, ...under] = background.split(" ");
  const [name, percent] = top.split("/");
  const colour = properties.get(`color-${name}`) ?? "";
  if (percent === undefined) {
    return colour;
  }
  return blend(colour, Number(percent) / 100, paint(properties, under.join(" ")));
}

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
          paint(properties, background),
        );
        if (ratio < 4.5) {
          failures.push(`${theme}: ${text} on ${background} is ${ratio.toFixed(2)}:1`);
        }
      }
    }

    expect(failures).toEqual([]);
  });

  // The selection is the accent. Besides the text on it (accent-foreground on
  // accent, above), it has to be seen against what it is drawn over: plain
  // code, the cited lines (raised surface) and the changed diff lines.
  // rendered/states.rendered.ts checks the same in Chrome.
  it("selection stands apart", () => {
    const failures: string[] = [];

    for (const theme of THEMES) {
      const properties = themeProperties(theme);
      for (const background of [
        "code-background",
        "surface-raised",
        "diff-add/20 code-background",
        "diff-remove/20 code-background",
      ]) {
        const ratio = contrastRatio(
          properties.get("color-accent") ?? "",
          paint(properties, background),
        );
        if (ratio < 3) {
          failures.push(`${theme}: accent on ${background} is ${ratio.toFixed(2)}:1`);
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
