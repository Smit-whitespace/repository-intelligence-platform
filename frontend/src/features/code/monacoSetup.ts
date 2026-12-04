/**
 * Monaco for the read-only code panel. Only `MonacoView.tsx` imports this
 * module, and the panel loads that view lazily, so Monaco stays out of the
 * entry chunk and never loads in tests.
 *
 * Syntax colouring comes from Monaco's Monarch grammars ("basic languages"),
 * which run in the page. Of the web workers only the editor worker is
 * configured: the TypeScript, JSON, CSS and HTML language services (and
 * their workers) are left out on purpose.
 */
import { editor, Range } from "monaco-editor/esm/vs/editor/editor.api.js";
// The grammars CodePanel's extension map can ask for; each loads on first use.
import "monaco-editor/esm/vs/basic-languages/python/python.contribution.js";
import "monaco-editor/esm/vs/basic-languages/typescript/typescript.contribution.js";
import "monaco-editor/esm/vs/basic-languages/javascript/javascript.contribution.js";
import "monaco-editor/esm/vs/basic-languages/markdown/markdown.contribution.js";
import "monaco-editor/esm/vs/basic-languages/css/css.contribution.js";
import "monaco-editor/esm/vs/basic-languages/html/html.contribution.js";
import "monaco-editor/esm/vs/basic-languages/yaml/yaml.contribution.js";
import "monaco-editor/esm/vs/basic-languages/ini/ini.contribution.js";
import "monaco-editor/esm/vs/basic-languages/shell/shell.contribution.js";
import "monaco-editor/esm/vs/basic-languages/go/go.contribution.js";
import "monaco-editor/esm/vs/basic-languages/rust/rust.contribution.js";
import "monaco-editor/esm/vs/basic-languages/java/java.contribution.js";
import "monaco-editor/esm/vs/basic-languages/csharp/csharp.contribution.js";
import "monaco-editor/esm/vs/basic-languages/sql/sql.contribution.js";
import EditorWorker from "monaco-editor/esm/vs/editor/editor.worker.js?worker";
import { DARK_THEMES, isThemeChoice, type ResolvedTheme } from "@/theme/resolveTheme";
import { tripletToHex } from "@/theme/tokenColor";
import type { COLOR_TOKENS } from "@/theme/tokens";

self.MonacoEnvironment = {
  getWorker: () => new EditorWorker(),
};

export { editor, Range };

type ColorToken = (typeof COLOR_TOKENS)[number];

/** Monaco theme colour keys and the app token each one takes. */
const EDITOR_COLORS: ReadonlyArray<readonly [string, ColorToken]> = [
  ["editor.background", "code-background"],
  ["editorGutter.background", "code-background"],
  ["editor.foreground", "foreground"],
  ["editorLineNumber.foreground", "muted-foreground"],
  ["editorLineNumber.activeForeground", "foreground"],
  ["editorCursor.foreground", "accent"],
  ["editor.selectionBackground", "selection"],
  ["editor.inactiveSelectionBackground", "selection"],
  ["editorIndentGuide.background1", "border"],
  ["editorWidget.background", "surface-raised"],
  ["editorWidget.border", "border"],
  ["focusBorder", "focus"],
];

/** Syntax token scopes coloured from app tokens; the rest come from Monaco's base theme. */
const SYNTAX_COLORS: ReadonlyArray<readonly [string, ColorToken, string?]> = [
  ["comment", "muted-foreground", "italic"],
  ["keyword", "accent"],
];

/** The theme ThemeProvider applied; Workbench dark (the `:root` tokens) before it runs. */
function appTheme(): ResolvedTheme {
  const theme = document.documentElement.dataset.theme;
  return isThemeChoice(theme) && theme !== "system" ? theme : "workbench-dark";
}

/**
 * The Monaco theme for an app theme, built from the token values in effect
 * on `<html>` right now, so it must be called while that theme is applied.
 * A token that cannot be read is left to Monaco's base theme.
 */
function themeData(theme: ResolvedTheme): editor.IStandaloneThemeData {
  const style = getComputedStyle(document.documentElement);
  const hex = (token: ColorToken) =>
    tripletToHex(style.getPropertyValue(`--color-${token}`));

  const colors: Record<string, string> = {};
  for (const [key, token] of EDITOR_COLORS) {
    const value = hex(token);
    if (value) colors[key] = value;
  }

  const rules: editor.ITokenThemeRule[] = [];
  for (const [scope, token, fontStyle] of SYNTAX_COLORS) {
    const value = hex(token);
    if (value) rules.push({ token: scope, foreground: value.slice(1), fontStyle });
  }

  return { base: DARK_THEMES.has(theme) ? "vs-dark" : "vs", inherit: true, rules, colors };
}

/**
 * Gives Monaco the app's current theme (one Monaco theme per app theme,
 * named `rip-<theme>`) and switches whenever ThemeProvider changes
 * `data-theme`. Returns a function that stops following.
 */
export function followAppTheme(): () => void {
  const apply = () => {
    const theme = appTheme();
    editor.defineTheme(`rip-${theme}`, themeData(theme));
    editor.setTheme(`rip-${theme}`);
  };
  apply();

  const observer = new MutationObserver(apply);
  observer.observe(document.documentElement, {
    attributes: true,
    attributeFilter: ["data-theme"],
  });
  return () => observer.disconnect();
}

/** The theme's monospace stack, so code matches the rest of the app. */
export function monoFontFamily(): string | undefined {
  const value = getComputedStyle(document.documentElement).getPropertyValue("--font-mono");
  return value.trim() || undefined;
}
