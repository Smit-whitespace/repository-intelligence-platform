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
import { isThemeChoice, type ResolvedTheme } from "@/theme/resolveTheme";
import { buildMonacoTheme } from "./monacoTheme";

self.MonacoEnvironment = {
  getWorker: () => new EditorWorker(),
};

export { editor, Range };

/** The theme ThemeProvider applied; Workbench dark (the `:root` tokens) before it runs. */
function appTheme(): ResolvedTheme {
  const theme = document.documentElement.dataset.theme;
  return isThemeChoice(theme) && theme !== "system" ? theme : "workbench-dark";
}

/**
 * Gives Monaco the app's current theme (one Monaco theme per app theme,
 * named `rip-<theme>`) and switches whenever ThemeProvider changes
 * `data-theme`. Returns a function that stops following.
 */
export function followAppTheme(): () => void {
  const apply = () => {
    const theme = appTheme();
    // The token values in effect on <html> now, i.e. those of `theme`.
    const style = getComputedStyle(document.documentElement);
    editor.defineTheme(
      `rip-${theme}`,
      buildMonacoTheme(theme, (token) => style.getPropertyValue(`--color-${token}`)),
    );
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
