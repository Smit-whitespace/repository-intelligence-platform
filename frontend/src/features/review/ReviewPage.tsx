import { useEffect, useRef, useState } from "react";
import { EmptyState } from "@/components/common/EmptyState";
import { Button } from "@/components/ui/Button";
import { PageHeader } from "@/components/ui/PageHeader";
import { createSseClient, StreamError } from "@/lib/sse/sseClient";
import { formatCount } from "@/lib/utils/format";
import { useProjectStore } from "@/stores/projectStore";
import { useUiStore } from "@/stores/uiStore";
import type {
  ReviewChecks,
  ReviewFinding,
  ReviewImpact,
  ReviewOpinion,
  ReviewProgress,
} from "@/types/api";
import { RangeButton } from "../chat/CitationMarks";
import { Impact } from "./Impact";
import { Opinion } from "./Opinion";

type Stream = ReturnType<typeof createSseClient>;

type Run = {
  status: "idle" | "running" | "done" | "stopped" | "failed";
  checks: ReviewChecks | null;
  impact: ReviewImpact | null;
  progress: ReviewProgress | null;
  opinion: ReviewOpinion | null;
  error: string | null;
  /** The stream ended with no result and no message from the server. */
  unfinished: boolean;
};

const IDLE: Run = {
  status: "idle",
  checks: null,
  impact: null,
  progress: null,
  opinion: null,
  error: null,
  unfinished: false,
};

const UNFINISHED = "The review stopped before it finished.";
const STILL_VALID = " The pattern findings above are still valid.";

/** Why a stream was refused: the server's own message if it sent one, else a sentence for the status. */
function startError(error: Error): string {
  if (error instanceof StreamError && error.detail) {
    return error.detail;
  }

  const status = error instanceof StreamError ? error.status : null;

  if (status === 400) {
    return "This project is not the top folder of a git repository, so there are no staged changes to review.";
  }

  if (status === 403) {
    return "This folder is not a registered project.";
  }

  if (status === 404) {
    return "This folder no longer exists.";
  }

  return UNFINISHED;
}

function parse(data: string): Record<string, unknown> | null {
  try {
    const value: unknown = JSON.parse(data);

    return value !== null && typeof value === "object" ? (value as Record<string, unknown>) : null;
  } catch {
    return null;
  }
}

export function ReviewPage() {
  const root = useProjectStore((state) => state.activeProject?.root_directory ?? null);
  const [run, setRun] = useState<Run>(IDLE);
  const [showProblems, setShowProblems] = useState(false);
  const streamRef = useRef<Stream | null>(null);
  // Events of a review that was stopped, or replaced, must not change the page.
  const runIdRef = useRef(0);

  function close() {
    runIdRef.current += 1;
    streamRef.current?.close();
    streamRef.current = null;
  }

  // Leaving the page, or choosing another project, stops the review and forgets it.
  useEffect(
    () => () => {
      close();
      setRun(IDLE);
    },
    [root],
  );

  function begin() {
    if (!root) {
      return;
    }

    close();
    const id = runIdRef.current;
    // Only a review that is still running takes in events; the first line of
    // defence is the run counter, this is the second.
    const update = (change: (run: Run) => Run) => {
      if (runIdRef.current === id) {
        setRun((run) => (run.status === "running" ? change(run) : run));
      }
    };

    setShowProblems(false);
    setRun({ ...IDLE, status: "running" });
    streamRef.current = createSseClient(
      `/review/staged/stream?${new URLSearchParams({ root_directory: root }).toString()}`,
      {
        onMessage: () => {},
        onEvent: (event, data) => {
          const payload = parse(data);

          if (!payload) {
            return;
          }

          if (event === "checks") {
            update((run) => ({ ...run, checks: payload as unknown as ReviewChecks }));
          } else if (event === "impact") {
            update((run) => ({ ...run, impact: payload as unknown as ReviewImpact }));
          } else if (event === "progress") {
            update((run) => ({ ...run, progress: payload as unknown as ReviewProgress }));
          } else if (event === "opinion") {
            update((run) => ({
              ...run,
              status: "done",
              progress: null,
              opinion: payload as unknown as ReviewOpinion,
            }));
          } else if (event === "error") {
            const detail = typeof payload.detail === "string" && payload.detail ? payload.detail : null;

            update((run) => ({
              ...run,
              status: "failed",
              progress: null,
              error: detail ?? UNFINISHED,
              unfinished: detail === null,
            }));
          } else {
            return;
          }

          if (event === "opinion" || event === "error") {
            if (runIdRef.current === id) {
              streamRef.current?.close();
              streamRef.current = null;
            }
          }
        },
        onDone: () =>
          update((run) => ({
            ...run,
            status: "failed",
            progress: null,
            error: UNFINISHED,
            unfinished: true,
          })),
        onError: (error) =>
          update((run) => ({
            ...run,
            status: "failed",
            progress: null,
            error: startError(error),
            unfinished: startError(error) === UNFINISHED,
          })),
      },
    );
  }

  function stop() {
    close();
    setRun((run) => ({ ...run, status: "stopped", progress: null }));
  }

  const running = run.status === "running";
  const valid = run.checks ? STILL_VALID : "";
  const status = running
    ? progressText(run)
    : run.status === "done"
      ? "Review finished."
      : run.status === "stopped"
        ? `Review stopped.${valid}`
        : "";

  return (
    <section className="animate-fade-in flex h-full min-w-0 flex-col">
      <PageHeader
        title="Review"
        description="Check the staged git changes before you commit them."
        actions={
          root ? (
            running ? (
              <Button variant="secondary" onClick={stop}>
                Stop
              </Button>
            ) : (
              <Button onClick={begin}>
                {run.status === "failed" ? "Try again" : "Review staged changes"}
              </Button>
            )
          ) : null
        }
      />

      <div className="mt-6 min-w-0 flex-1 space-y-6 overflow-y-auto break-anywhere">
        {!root ? (
          <EmptyState
            title="No project open"
            description="Open a project before reviewing its staged changes."
          />
        ) : null}

        {root && run.status === "idle" ? (
          <p className="max-w-[72ch] text-sm leading-relaxed text-muted-foreground">
            The pattern checks run first. Then RIP looks for places the change may have broken. Last,
            the configured model reads only the staged changes and gives an opinion that can be wrong
            and takes about a minute on a laptop. Nothing is blocked or changed.
          </p>
        ) : null}

        {/* One region for the whole review, so a reader hears each step and the end. */}
        <p
          role="status"
          aria-live="polite"
          className={status ? "flex items-center gap-2 text-sm text-muted-foreground" : "sr-only"}
        >
          {running ? (
            <span aria-hidden="true" className="h-1.5 w-1.5 animate-pulse rounded-full bg-accent" />
          ) : null}
          {status}
        </p>

        {run.checks && root ? <Checks checks={run.checks} root={root} /> : null}

        {run.impact && root ? <Impact impact={run.impact} root={root} /> : null}

        {run.error ? (
          <p
            role="alert"
            className="rounded-[var(--radius-sm)] border border-danger/30 bg-danger/10 px-4 py-3 text-sm text-danger"
          >
            {run.unfinished ? `${run.error}${valid}` : run.error}
          </p>
        ) : null}

        {run.opinion && root ? (
          <Opinion
            opinion={run.opinion}
            checks={run.checks}
            root={root}
            showProblems={showProblems}
            onShowProblems={() => setShowProblems(true)}
          />
        ) : null}
      </div>
    </section>
  );
}

function progressText(run: Run): string {
  const progress = run.progress;

  if (progress) {
    return progress.phase === "reading"
      ? `Reading part ${progress.number} of ${progress.total}…`
      : `Checking problem ${progress.number} of ${progress.total}…`;
  }

  if (!run.checks) {
    return "Running the pattern checks…";
  }

  return run.impact ? "Waiting for the model…" : "Looking for what the change may have broken…";
}

export function Checks({ checks, root }: { checks: ReviewChecks; root: string }) {
  const openFile = useUiStore((state) => state.openFile);
  const keysOnly = Object.fromEntries(
    Object.entries(checks.not_checked)
      .map(([kind, count]): [string, number] => [kind, count - (checks.not_read[kind] ?? 0)])
      .filter(([, count]) => count > 0),
  );
  const notRead = checks.not_read;
  const judged = new Set(checks.import_rules_and_keys);
  const longLines = checks.long_lines.map((item) => `${item.path}:${item.line}`);
  const places: [string, string[]][] = [
    ["Checked by the import rules, and otherwise for keys only", checks.import_rules_and_keys],
    ["Checked by the import rules only", checks.import_rules_only],
    [
      "Checked for keys only (line over 1,000 characters)",
      longLines.filter((place) => !judged.has(place)),
    ],
    [
      "Checked for keys only (generated or minified)",
      checks.generated.filter((path) => !judged.has(path)),
    ],
  ];

  return (
    <section aria-labelledby="review-findings" className="max-w-[72ch] space-y-2">
      <h2 id="review-findings" className="text-sm font-semibold text-foreground">
        Pattern findings
      </h2>
      {checks.not_run.length ? (
        <ul className="space-y-1 rounded-[var(--radius-sm)] border border-warning/40 bg-warning/10 px-4 py-3 text-sm text-warning">
          {checks.not_run.map((item) => (
            <li key={item.check}>{`Did not run: ${item.check} (${item.reason})`}</li>
          ))}
        </ul>
      ) : null}
      <p className="text-xs text-muted-foreground">
        {`${formatCount(checks.findings.length, "finding")}. Checked ${formatCount(checks.checked_files, "file")}, ${formatCount(checks.changed_lines, "changed line")}.`}
      </p>
      {checks.findings.length ? (
        <ul className="space-y-2">
          {checks.findings.map((finding, index) => (
            <li key={index} className="text-sm">
              <FindingRow
                finding={finding}
                onOpen={() =>
                  openFile({ rootDirectory: root, path: finding.path, line: finding.line ?? 1, endLine: null })
                }
              />
            </li>
          ))}
        </ul>
      ) : null}
      {Object.keys(keysOnly).length ? (
        <p className="text-xs text-muted-foreground">
          {`Checked for keys only: ${filesByKind(keysOnly)} — no other rules for these files.`}
        </p>
      ) : null}
      {Object.keys(notRead).length ? (
        <p className="text-xs text-muted-foreground">
          {`Not checked: ${filesByKind(notRead)} — not text, or part of RIP's own check rules.`}
        </p>
      ) : null}
      {places.map(([what, found]) =>
        found.length ? (
          <p key={what} className="text-xs text-muted-foreground">
            {`${what}: ${found.join(", ")}`}
          </p>
        ) : null,
      )}
      {checks.keys_only_tests ? (
        <p className="text-xs text-muted-foreground">
          In test files, only quoted or assigned values are checked for keys.
        </p>
      ) : null}
    </section>
  );
}

function filesByKind(counts: Record<string, number>): string {
  const total = Object.values(counts).reduce((sum, count) => sum + count, 0);

  return `${formatCount(total, "file")} (${Object.keys(counts).sort().join(", ")})`;
}

/** The check about a secret file: the workspace never opens such a file. */
const SECRET_FILE_CHECK = "RIP-S3";

/**
 * A finding opens the working file only where its place is one in that file: not
 * on a removed line (its number is a committed one), not for a secret file, and
 * not where masking changed the path.
 */
function canOpen(finding: ReviewFinding): boolean {
  return (
    !finding.path_hidden && finding.side !== "removed" && finding.check_id !== SECRET_FILE_CHECK
  );
}

function FindingRow({ finding, onOpen }: { finding: ReviewFinding; onOpen: () => void }) {
  const line = finding.line ?? 1;
  const place = finding.line === null ? finding.path : `${finding.path}:${finding.line}`;

  return (
    <>
      <span className="font-mono text-xs text-muted-foreground">{finding.check_id}</span>
      {canOpen(finding) ? (
        <RangeButton range={{ path: finding.path, start: line, end: line }} label={place} onOpen={onOpen} />
      ) : (
        <span className="mx-0.5 font-mono text-xs text-muted-foreground">
          {finding.path_hidden ? "path hidden" : place}
        </span>
      )}
      {finding.side === "removed" ? <span className="text-xs text-muted-foreground">(removed)</span> : null}
      <span> {finding.message}</span>
      {finding.informational ? <span className="text-xs text-muted-foreground"> (informational)</span> : null}
      {finding.self_accepted ? <span className="text-xs text-muted-foreground"> (self-accepted)</span> : null}
    </>
  );
}

