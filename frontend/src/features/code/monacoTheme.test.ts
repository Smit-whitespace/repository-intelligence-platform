import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
import { describe, expect, it } from "vitest";
import { contrastRatio, RESOLVED_THEMES, themeProperties } from "@/test/themeTokens";
import type { ResolvedTheme } from "@/theme/resolveTheme";
import { buildMonacoTheme } from "./monacoTheme";

/** Monaco's base themes, read as text: Monaco itself never loads in tests. */
const baseThemes = readFileSync(
  createRequire(import.meta.url).resolve(
    "monaco-editor/esm/vs/editor/standalone/common/themes.js",
  ),
  "utf-8",
);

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

  it("keeps every text colour at WCAG AA on the code background", () => {
    const failures: string[] = [];

    for (const theme of RESOLVED_THEMES) {
      const { data, codeBackground } = themeFor(theme);
      const textColors: Array<[string, string | undefined]> = [
        ...data.rules.map((rule): [string, string | undefined] => [
          `rule "${rule.token}"`,
          rule.foreground,
        ]),
        ["editor.foreground", data.colors["editor.foreground"]],
        ["editorLineNumber.foreground", data.colors["editorLineNumber.foreground"]],
        ["editorLineNumber.activeForeground", data.colors["editorLineNumber.activeForeground"]],
      ];

      for (const [name, color] of textColors) {
        if (color === undefined) {
          failures.push(`${theme}: ${name} has no colour`);
          continue;
        }
        const ratio = contrastRatio(color, codeBackground);
        if (ratio < 4.5) {
          failures.push(`${theme}: ${name} is ${ratio.toFixed(2)}:1`);
        }
      }
    }

    expect(failures).toEqual([]);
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
