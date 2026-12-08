/**
 * The page the rendered checks open (`npm run test:rendered`). It shows the
 * code panel's states with the real components: plain code, cited lines
 * (10 to 15) and the lines of a diff, so Playwright can select text and
 * read the drawn pixels. The theme comes from `?theme=`. Vite builds only
 * `index.html`, so this page never ships.
 */
import React from "react";
import ReactDOM from "react-dom/client";
import MonacoView from "@/features/code/MonacoView";
import { editor } from "@/features/code/monacoSetup";
import { DiffView } from "@/features/editing/DiffView";
import { isThemeChoice } from "@/theme/resolveTheme";
import "@/assets/styles.css";

const theme = new URLSearchParams(window.location.search).get("theme");
document.documentElement.dataset.theme =
  isThemeChoice(theme) && theme !== "system" ? theme : "workbench-dark";

/** Thirty lines of ordinary code, long enough that no line is blank. */
const CODE = Array.from(
  { length: 30 },
  (_, index) => `const value${index + 1} = compute("line ${index + 1}", ${index + 1});`,
).join("\n");

const DIFF = ["@@ -1,2 +1,2 @@", "+const added = true;", "-const removed = false;"].join("\n");

// The checks reach the editor through here to select text and read its layout.
declare global {
  interface Window {
    __rendered: { editor: typeof editor };
  }
}
window.__rendered = { editor };

ReactDOM.createRoot(document.getElementById("root") as HTMLElement).render(
  <React.StrictMode>
    <div style={{ width: 640 }}>
      <div id="code" style={{ height: 420 }}>
        <MonacoView
          value={CODE}
          firstLineNumber={1}
          revealLine={10}
          revealEndLine={15}
          language="typescript"
          onNearEdge={() => {}}
        />
      </div>
      <div id="diff" style={{ marginTop: 16 }}>
        <DiffView diff={DIFF} />
      </div>
    </div>
  </React.StrictMode>,
);
