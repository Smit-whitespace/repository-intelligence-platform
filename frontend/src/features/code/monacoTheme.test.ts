import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
import { describe, expect, it } from "vitest";
import { contrastRatio, RESOLVED_THEMES, themeProperties } from "@/test/themeTokens";
import type { ResolvedTheme } from "@/theme/resolveTheme";
import { tripletToHex } from "@/theme/tokenColor";
import { buildMonacoTheme, selectedTextDecorations } from "./monacoTheme";

/** A Monaco source file, read as text: Monaco itself never loads in tests. */
function monacoSource(file: string): string {
  return readFileSync(
    createRequire(import.meta.url).resolve(`monaco-editor/esm/vs/${file}`),
    "utf-8",
  );
}

const baseThemes = monacoSource("editor/standalone/common/themes.js");

/**
 * The bracket pair colours this Monaco defines (on by default): editor
 * colours, not token rules, so the base theme scopes do not include them.
 */
const BRACKET_COLORS = [
  ...monacoSource("editor/common/core/editorColorRegistry.js").matchAll(
    /registerColor\('(editorBracketHighlight\.[\w.]*foreground\w*)'/gi,
  ),
].map(([, id]) => id);

/** Editor colours that paint text on the code background. */
const CODE_TEXT_COLORS = [
  "editor.foreground",
  "editorLineNumber.foreground",
  "editorLineNumber.activeForeground",
  "editorLineNumber.dimmedForeground",
  "editorLink.activeForeground",
  ...BRACKET_COLORS,
];

/** The token scopes a Monaco base theme gives a foreground colour. */
function baseForegroundScopes(name: "vs" | "vs_dark"): string[] {
  const block = new RegExp(`const ${name} = \\{([\\s\\S]*?)\\n\\};`).exec(baseThemes)?.[1];
  if (!block) {
    throw new Error(`themes.js has no ${name} theme`);
  }
  return [...block.matchAll(/\{ token: '([^']*)', foreground:/g)].map(([, scope]) => scope);
}

function themeFor(theme: ResolvedTheme) {
  const properties = themeProperties(theme);
  return {
    data: buildMonacoTheme(theme, (token) => properties.get(`color-${token}`) ?? ""),
    codeBackground: properties.get("color-code-background") ?? "",
  };
}

describe("buildMonacoTheme", () => {
  it("colours every scope the base themes colour, so none keeps Monaco's palette", () => {
    const scopes = [...new Set([...baseForegroundScopes("vs"), ...baseForegroundScopes("vs_dark")])];
    expect(scopes.length).toBeGreaterThan(40);

    for (const theme of RESOLVED_THEMES) {
      const covered = new Set(
        themeFor(theme)
          .data.rules.filter((rule) => rule.foreground)
          .map((rule) => rule.token),
      );
      expect(scopes.filter((scope) => !covered.has(scope)), theme).toEqual([]);
    }
  });

  it("knows the bracket pair colours of this Monaco", () => {
    expect(BRACKET_COLORS).toContain("editorBracketHighlight.foreground1");
    expect(BRACKET_COLORS).toContain("editorBracketHighlight.unexpectedBracket.foreground");
  });

  it("keeps every text colour at WCAG AA on its background", () => {
    const failures: string[] = [];

    for (const theme of RESOLVED_THEMES) {
      const { data, codeBackground } = themeFor(theme);
      // [what, text colour, background it is drawn on]
      const textColors: Array<[string, string | undefined, string | undefined]> = [
        ...data.rules.map((rule): [string, string | undefined, string] => [
          `rule "${rule.token}"`,
          rule.foreground,
          codeBackground,
        ]),
        ...CODE_TEXT_COLORS.map((key): [string, string | undefined, string] => [
          key,
          data.colors[key],
          codeBackground,
        ]),
        [
          "editorWidget.foreground",
          data.colors["editorWidget.foreground"],
          data.colors["editorWidget.background"],
        ],
      ];

      for (const [name, color, background] of textColors) {
        if (color === undefined || background === undefined) {
          failures.push(`${theme}: ${name} has no colour`);
          continue;
        }
        const ratio = contrastRatio(color, background);
        if (ratio < 4.5) {
          failures.push(`${theme}: ${name} is ${ratio.toFixed(2)}:1`);
        }
      }
    }

    expect(failures).toEqual([]);
  });

  it("draws the selection in the accent, and selected text in the accent's text colour", () => {
    const selection = { startLineNumber: 2, startColumn: 5, endLineNumber: 4, endColumn: 1 };

    const decorations = selectedTextDecorations([selection]);
    expect(decorations).toEqual([
      { range: selection, options: { inlineClassName: "selected-code" } },
    ]);
    // Monaco turns any other character in a decoration's class into a space.
    expect(decorations[0].options.inlineClassName).toMatch(/^[a-z0-9_-]+$/i);

    const failures: string[] = [];
    for (const theme of RESOLVED_THEMES) {
      const properties = themeProperties(theme);
      const accent = tripletToHex(properties.get("color-accent") ?? "");
      const onAccent = properties.get("color-accent-foreground") ?? "";
      const { colors } = themeFor(theme).data;
      for (const key of ["editor.selectionBackground", "editor.inactiveSelectionBackground"]) {
        if (colors[key] !== accent) failures.push(`${theme}: ${key} is ${colors[key]}, not the accent`);
        const ratio = contrastRatio(onAccent, colors[key] ?? "");
        if (ratio < 4.5) failures.push(`${theme}: accent-foreground on ${key} is ${ratio.toFixed(2)}:1`);
      }
    }
    expect(failures).toEqual([]);
  });

  it("draws other occurrences of the selected text in a fainter accent", () => {
    for (const theme of RESOLVED_THEMES) {
      const accent = tripletToHex(themeProperties(theme).get("color-accent") ?? "");
      expect(themeFor(theme).data.colors["editor.selectionHighlightBackground"], theme).toBe(
        `${accent}4D`,
      );
    }
  });

  it("marks nothing for a cursor that selects no text", () => {
    const cursor = { startLineNumber: 3, startColumn: 7, endLineNumber: 3, endColumn: 7 };

    expect(selectedTextDecorations([cursor])).toEqual([]);
  });

  it("uses the dark base for dark themes", () => {
    expect(themeFor("workbench-dark").data.base).toBe("vs-dark");
    expect(themeFor("instrument").data.base).toBe("vs-dark");
    expect(themeFor("workbench-light").data.base).toBe("vs");
    expect(themeFor("paper").data.base).toBe("vs");
  });

  it("leaves a token it cannot read to Monaco's base theme", () => {
    const data = buildMonacoTheme("paper", () => "");

    expect(data.rules).toEqual([]);
    expect(data.colors).toEqual({});
  });
});
