/**
 * The page the rendered checks open (`npm run test:rendered`). It shows the
 * code panel's states with the real components: plain code, cited lines
 * (10 to 15) and the lines of a diff, so Playwright can select text and
 * read the drawn pixels. The theme comes from `?theme=`. Vite builds only
 * `index.html`, so this page never ships. With `?view=review` it shows the
 * Review page's parts instead (a finding, places to check, cited, changed and unverified lines,
 * an open "Show change", a problem), in a column as wide as the page at 800 px.
 */
import React from "react";
import ReactDOM from "react-dom/client";
import MonacoView from "@/features/code/MonacoView";
import { editor } from "@/features/code/monacoSetup";
import { DiffView } from "@/features/editing/DiffView";
import { Impact } from "@/features/review/Impact";
import { Checks } from "@/features/review/ReviewPage";
import { StatefulOpinion } from "./StatefulOpinion";
import type { ImpactData, ReviewChecks, ReviewOpinion } from "@/types/api";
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

/** 120 characters without a space, like a deep path. */
const LONG_PATH = Array.from({ length: 12 }, (_, index) => `directory_${index}`)
  .join("/")
  .padEnd(120, "x")
  .slice(0, 120);

const REVIEW_CHECKS: ReviewChecks = {
  findings: [
    {
      check_id: "debug-print",
      path: "src/app.py",
      line: 12,
      side: "added",
      message: "A print call is left in.",
      informational: false,
      accepted: false,
      self_accepted: false,
      reason: null,
      blocks: false,
    },
  ],
  checked_files: 2,
  changed_lines: 9,
  not_checked: {},
  not_read: {},
  keys_only_tests: 0,
  import_rules_and_keys: [],
  import_rules_only: [],
  generated: [],
  long_lines: [],
  long_lines_skipped: 0,
  not_run: [{ check: "weakened tests and errors", reason: "RuntimeError" }],
  not_followed: [],
  seconds: 0.1,
};

const REVIEW_IMPACT: ImpactData = {
  items: [
    {
      path: "src/tokens.py",
      name: "count_tokens",
      what: "was removed",
      places: [
        {
          path: "src/service.py",
          path_hidden: false,
          line: 19,
          inside: "",
          note: null,
          is_import: true,
          more_uses: 1,
        },
        {
          path: LONG_PATH,
          path_hidden: false,
          line: 4,
          inside: "",
          note: "changed in your working copy, not staged",
          is_import: false,
          more_uses: 0,
        },
      ],
      more: 0,
      already_updated: 1,
      through: null,
      called_by: null,
    },
  ],
  others: [],
  other_places: 0,
  tests: ["tests/test_tokens.py"],
  not_followed: [],
  partly_read: [],
  missing: 0,
  untracked: 1,
  not_read: [],
  not_compared: [],
  not_looked_for: null,
  changed_aliases: [],
  may_be_incomplete: "This list may be incomplete: RIP cannot follow every call.",
};

const REVIEW_OPINION: ReviewOpinion = {
  model: "qwen3:8b",
  runs_on: "this machine",
  changes: [
    { text: "Before: x was 1. Now: x is `2`.", labels: ["E1"], status: "cited", reason: null },
    { text: "The long path was edited after staging.", labels: ["E2"], status: "cited", reason: null },
    { text: "Something else changed.", labels: [], status: "unverified", reason: "missing" },
  ],
  problems: [
    {
      text: "It breaks the lookup",
      labels: ["E1"],
      status: "cited",
      reason: null,
      fails_when: "x is empty",
      second_look: "confirmed",
      explanation: "It does.",
    },
  ],
  excerpts: {
    E1: {
      label: "E1",
      path: "src/app.py",
      start_line: 10,
      end_line: 13,
      removed_start: null,
      removed_end: null,
      text: " keep = 1\n-old = 2\n+new = 3\n keep = 4",
    },
    E2: {
      label: "E2",
      path: LONG_PATH,
      start_line: 1,
      end_line: 3,
      removed_start: null,
      removed_end: null,
      text: "+added = True",
    },
  },
  files: ["src/app.py", LONG_PATH],
  left_out: [],
  seconds: 41,
  changed_in_working_copy: ["E2"],
};

const showReview = new URLSearchParams(window.location.search).get("view") === "review";

ReactDOM.createRoot(document.getElementById("root") as HTMLElement).render(
  showReview ? (
    <React.StrictMode>
      <div
        id="review"
        className="min-w-0 space-y-6 overflow-y-auto break-anywhere bg-background p-4 text-foreground"
        style={{ width: 800 }}
      >
        <Checks checks={REVIEW_CHECKS} root="A:/repo" />
        <Impact impact={REVIEW_IMPACT} root="A:/repo" />
        <Impact impact={{ error: "the impact list did not work (ValueError)" }} root="A:/repo" />
        <StatefulOpinion opinion={REVIEW_OPINION} checks={REVIEW_CHECKS} root="A:/repo" />
      </div>
    </React.StrictMode>
  ) : (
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
  </React.StrictMode>
  ),
);
