/**
 * The code panel's Monaco themes, built from the app's colour tokens.
 * Kept apart from `monacoSetup.ts` so it loads (and is tested) without
 * Monaco; `monacoSetup.ts` supplies the token values from computed styles.
 */
import { DARK_THEMES, type ResolvedTheme } from "@/theme/resolveTheme";
import { tripletToHex } from "@/theme/tokenColor";
import type { COLOR_TOKENS } from "@/theme/tokens";

export type ColorToken = (typeof COLOR_TOKENS)[number];

/** Monaco's `editor.IStandaloneThemeData`, restated so this module needs no Monaco import. */
export type MonacoThemeData = {
  base: "vs" | "vs-dark";
  inherit: boolean;
  rules: Array<{ token: string; foreground?: string; fontStyle?: string }>;
  colors: Record<string, string>;
};

/**
 * Monaco theme colour keys and the app token each one takes. Every colour
 * that draws text is here and meets WCAG AA on its background: code text
 * on `code-background`, widget text (find, hover) on `surface-raised`.
 */
const EDITOR_COLORS: ReadonlyArray<readonly [string, ColorToken, string?]> = [
  // A third element is an alpha, two hex digits, appended to the colour.
  ["editor.background", "code-background"],
  ["editorGutter.background", "code-background"],
  ["editor.foreground", "foreground"],
  ["editorLineNumber.foreground", "muted-foreground"],
  ["editorLineNumber.activeForeground", "foreground"],
  ["editorLineNumber.dimmedForeground", "muted-foreground"],
  ["editorLink.activeForeground", "accent"],
  // Bracket pair colourisation (on by default) cycles through these by
  // nesting level; three hues, repeated so no level keeps Monaco's colour.
  ["editorBracketHighlight.foreground1", "accent"],
  ["editorBracketHighlight.foreground2", "warning"],
  ["editorBracketHighlight.foreground3", "success"],
  ["editorBracketHighlight.foreground4", "accent"],
  ["editorBracketHighlight.foreground5", "warning"],
  ["editorBracketHighlight.foreground6", "success"],
  ["editorBracketHighlight.unexpectedBracket.foreground", "danger"],
  ["editorCursor.foreground", "accent"],
  // Selected text is drawn in the accent's text colour; see selectedTextDecorations.
  ["editor.selectionBackground", "accent"],
  ["editor.inactiveSelectionBackground", "accent"],
  // Other occurrences of the selected text: the accent at 30%, which keeps at
  // least 3:1 to the selection itself in every theme (the rendered checks).
  ["editor.selectionHighlightBackground", "accent", "4D"],
  ["editorIndentGuide.background1", "border"],
  ["editorWidget.background", "surface-raised"],
  ["editorWidget.foreground", "foreground"],
  ["editorWidget.border", "border"],
  ["focusBorder", "focus"],
];

/**
 * A colour for every token scope that Monaco's `vs` and `vs-dark` themes
 * colour (monaco-editor/esm/vs/editor/standalone/common/themes.js), so no
 * syntax colour is left to Monaco's palette, which is not readable on every
 * code background. Only tokens that meet WCAG AA on `code-background` in
 * every theme are used: foreground, muted-foreground, accent, success,
 * warning and danger.
 */
const SYNTAX_COLORS: ReadonlyArray<readonly [string, ColorToken, string?]> = [
  ["", "foreground"],
  ["invalid", "danger"],
  ["variable", "foreground"],
  ["variable.predefined", "accent"],
  ["variable.parameter", "foreground"],
  ["constant", "danger"],
  ["comment", "muted-foreground", "italic"],
  ["number", "danger"],
  ["number.hex", "danger"],
  ["regexp", "danger"],
  ["annotation", "muted-foreground"],
  ["type", "warning"],
  ["delimiter", "foreground"],
  ["delimiter.html", "muted-foreground"],
  ["delimiter.xml", "muted-foreground"],
  ["tag", "accent"],
  ["tag.id.pug", "accent"],
  ["tag.class.pug", "accent"],
  ["meta.scss", "muted-foreground"],
  ["meta.tag", "muted-foreground"],
  ["metatag", "muted-foreground"],
  ["metatag.content.html", "foreground"],
  ["metatag.html", "muted-foreground"],
  ["metatag.xml", "muted-foreground"],
  ["key", "accent"],
  ["string.key.json", "accent"],
  ["string.value.json", "success"],
  ["attribute.name", "accent"],
  ["attribute.value", "success"],
  ["attribute.value.number", "danger"],
  ["attribute.value.unit", "danger"],
  ["attribute.value.number.css", "danger"],
  ["attribute.value.unit.css", "danger"],
  ["attribute.value.hex.css", "danger"],
  ["attribute.value.html", "success"],
  ["attribute.value.xml", "success"],
  ["string", "success"],
  ["string.html", "success"],
  ["string.sql", "success"],
  ["string.yaml", "success"],
  ["keyword", "accent"],
  ["keyword.json", "danger"],
  ["keyword.flow", "accent"],
  ["keyword.flow.scss", "accent"],
  ["operator.scss", "muted-foreground"],
  ["operator.sql", "muted-foreground"],
  ["operator.swift", "muted-foreground"],
  ["predefined.sql", "accent"],
];

/** A span of the editor's text, as Monaco's `IRange`. */
export type EditorRange = {
  startLineNumber: number;
  startColumn: number;
  endLineNumber: number;
  endColumn: number;
};

/**
 * Selected text is drawn in the accent's text colour, as `::selection` does
 * in the rest of the app: not every syntax colour keeps AA contrast on the
 * accent, accent-foreground does. (Monaco recolours selected text itself
 * only in its high-contrast themes.) styles.css colours the class from the
 * accent-foreground token. Not a Tailwind class: Monaco keeps only letters, digits,
 * `-` and `_` of a decoration's class, so `!text-foreground` would lose its
 * `!` and with it the win over Monaco's token colours.
 */
export function selectedTextDecorations(selections: readonly EditorRange[]) {
  return selections
    .filter(
      (range) =>
        range.startLineNumber !== range.endLineNumber || range.startColumn !== range.endColumn,
    )
    .map((range) => ({ range, options: { inlineClassName: "selected-code" } }));
}

/**
 * The Monaco theme for an app theme. `tokenValue` gives a colour token's
 * value (a bare HSL triplet); a value that cannot be read leaves that
 * colour to Monaco's base theme.
 */
export function buildMonacoTheme(
  theme: ResolvedTheme,
  tokenValue: (token: ColorToken) => string,
): MonacoThemeData {
  const hex = (token: ColorToken) => tripletToHex(tokenValue(token));

  const colors: Record<string, string> = {};
  for (const [key, token, alpha] of EDITOR_COLORS) {
    const value = hex(token);
    if (value) colors[key] = value + (alpha ?? "");
  }

  const rules: MonacoThemeData["rules"] = [];
  for (const [scope, token, fontStyle] of SYNTAX_COLORS) {
    const value = hex(token);
    if (value) {
      rules.push({ token: scope, foreground: value.slice(1), ...(fontStyle ? { fontStyle } : {}) });
    }
  }

  return { base: DARK_THEMES.has(theme) ? "vs-dark" : "vs", inherit: true, rules, colors };
}
