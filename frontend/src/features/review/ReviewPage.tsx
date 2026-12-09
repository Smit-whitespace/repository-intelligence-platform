import { useEffect, useId, useRef, useState } from "react";
import { EmptyState } from "@/components/common/EmptyState";
import { Button } from "@/components/ui/Button";
import { PageHeader } from "@/components/ui/PageHeader";
import { createSseClient } from "@/lib/sse/sseClient";
import { cn } from "@/lib/utils/cn";
import { formatCount } from "@/lib/utils/format";
import { useProjectStore } from "@/stores/projectStore";
import { useUiStore } from "@/stores/uiStore";
import type {
  OpinionLine,
  OpinionProblem,
  ReviewChecks,
  ReviewExcerpt,
  ReviewFinding,
  ReviewOpinion,
  ReviewProgress,
} from "@/types/api";
import { RangeButton, UnverifiedMark } from "../chat/CitationMarks";

type Stream = ReturnType<typeof createSseClient>;

type Run = {
  status: "idle" | "running" | "done" | "stopped" | "failed";
  checks: ReviewChecks | null;
  progress: ReviewProgress | null;
  opinion: ReviewOpinion | null;
  error: string | null;
};

const IDLE: Run = { status: "idle", checks: null, progress: null, opinion: null, error: null };

const UNFINISHED = "The review stopped before it finished. The pattern findings above are still valid.";

/** What a failure before the stream starts means; the server's message is not sent with it. */
function startError(error: Error): string {
  const status = /status (\d+)/.exec(error.message)?.[1];

  if (status === "400") {
    return "This project is not the top folder of a git repository, so there are no staged changes to review.";
  }

  if (status === "403") {
    return "This folder is not a registered project.";
  }

  if (status === "404") {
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
  const [showRejected, setShowRejected] = useState(false);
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
    const current = () => runIdRef.current === id;

    setShowRejected(false);
    setRun({ ...IDLE, status: "running" });
    streamRef.current = createSseClient(
      `/review/staged/stream?${new URLSearchParams({ root_directory: root }).toString()}`,
      {
        onMessage: () => {},
        onEvent: (event, data) => {
          const payload = parse(data);

          if (!current() || !payload) {
            return;
          }

          if (event === "checks") {
            setRun((run) => ({ ...run, checks: payload as unknown as ReviewChecks }));
          } else if (event === "progress") {
            setRun((run) => ({ ...run, progress: payload as unknown as ReviewProgress }));
          } else if (event === "opinion") {
            streamRef.current?.close();
            streamRef.current = null;
            setRun((run) => ({
              ...run,
              status: "done",
              progress: null,
              opinion: payload as unknown as ReviewOpinion,
            }));
          } else if (event === "error") {
            streamRef.current?.close();
            streamRef.current = null;
            setRun((run) => ({
              ...run,
              status: "failed",
              progress: null,
              error: typeof payload.detail === "string" && payload.detail ? payload.detail : UNFINISHED,
            }));
          }
        },
        onDone: () => {
          if (current()) {
            setRun((run) =>
              run.status === "running"
                ? { ...run, status: "failed", progress: null, error: UNFINISHED }
                : run,
            );
          }
        },
        onError: (error) => {
          if (current()) {
            streamRef.current = null;
            setRun((run) =>
              run.status === "running"
                ? { ...run, status: "failed", progress: null, error: startError(error) }
                : run,
            );
          }
        },
      },
    );
  }

  function stop() {
    close();
    setRun((run) => ({ ...run, status: "stopped", progress: null }));
  }

  const running = run.status === "running";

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
            The pattern checks run first. Then the configured model reads only the staged changes and
            gives an opinion that can be wrong and takes about a minute on a laptop. Nothing is
            blocked or changed.
          </p>
        ) : null}

        {running ? (
          <p role="status" aria-live="polite" className="flex items-center gap-2 text-sm text-muted-foreground">
            <span aria-hidden="true" className="h-1.5 w-1.5 animate-pulse rounded-full bg-accent" />
            {progressText(run)}
          </p>
        ) : null}

        {run.checks && root ? <Checks checks={run.checks} root={root} /> : null}

        {run.status === "stopped" ? (
          <p className="text-sm text-muted-foreground">
            The review was stopped. The pattern findings above are still valid.
          </p>
        ) : null}

        {run.error ? (
          <p
            role="alert"
            className="rounded-[var(--radius-sm)] border border-danger/30 bg-danger/10 px-4 py-3 text-sm text-danger"
          >
            {run.error}
          </p>
        ) : null}

        {run.opinion && root ? (
          <Opinion
            opinion={run.opinion}
            checks={run.checks}
            root={root}
            showRejected={showRejected}
            onShowRejected={() => setShowRejected(true)}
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

  return run.checks ? "Waiting for the model…" : "Running the pattern checks…";
}

function Checks({ checks, root }: { checks: ReviewChecks; root: string }) {
  const openFile = useUiStore((state) => state.openFile);
  const skipped = Object.values(checks.not_checked).reduce((sum, count) => sum + count, 0);

  return (
    <section aria-labelledby="review-findings" className="max-w-[72ch] space-y-2">
      <h2 id="review-findings" className="text-sm font-semibold text-foreground">
        Pattern findings
      </h2>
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
      {skipped ? (
        <p className="text-xs text-muted-foreground">
          {`Not checked: ${formatCount(skipped, "file")} (${Object.keys(checks.not_checked).sort().join(", ")}) — no rules for these languages.`}
        </p>
      ) : null}
      {checks.generated.length ? (
        <p className="text-xs text-muted-foreground">
          {`Not checked (generated or minified): ${checks.generated.join(", ")}`}
        </p>
      ) : null}
    </section>
  );
}

function FindingRow({ finding, onOpen }: { finding: ReviewFinding; onOpen: () => void }) {
  const line = finding.line ?? 1;
  const place = finding.line === null ? finding.path : `${finding.path}:${finding.line}`;

  return (
    <>
      <span className="font-mono text-xs text-muted-foreground">{finding.check_id}</span>
      <RangeButton range={{ path: finding.path, start: line, end: line }} label={place} onOpen={onOpen} />
      {finding.side === "removed" ? <span className="text-xs text-muted-foreground">(removed)</span> : null}
      <span> {finding.message}</span>
      {finding.informational ? <span className="text-xs text-muted-foreground"> (informational)</span> : null}
      {finding.self_accepted ? <span className="text-xs text-muted-foreground"> (self-accepted)</span> : null}
    </>
  );
}

function Opinion({
  opinion,
  checks,
  root,
  showRejected,
  onShowRejected,
}: {
  opinion: ReviewOpinion;
  checks: ReviewChecks | null;
  root: string;
  showRejected: boolean;
  onShowRejected: () => void;
}) {
  const unreadable = opinion.left_out.filter((item) => item.reason === UNREADABLE);
  const rejected = opinion.problems.filter((problem) => problem.second_look === "rejected");
  const shown = showRejected
    ? opinion.problems
    : opinion.problems.filter((problem) => problem.second_look !== "rejected");
  const nothing =
    !opinion.files.length &&
    !opinion.changes.length &&
    !opinion.problems.length &&
    !unreadable.length;
  const notReviewed = opinion.left_out
    .filter((item) => item.reason !== UNREADABLE)
    .map((item) => `${item.path} (${item.reason})`);

  if (nothing) {
    const staged = (checks?.checked_files ?? 0) > 0 || opinion.left_out.length > 0;

    return (
      <div className="max-w-[72ch] space-y-2">
        {staged ? (
          <p className="text-sm">Nothing to review: no staged changes the model can read.</p>
        ) : (
          <EmptyState
            title="Nothing is staged"
            description="Stage changes with git add, then review again."
          />
        )}
        {notReviewed.length ? (
          <p className="text-xs text-muted-foreground">{`Not reviewed: ${notReviewed.join(", ")}`}</p>
        ) : null}
      </div>
    );
  }

  const footer = [
    `Reviewed ${formatCount(opinion.files.length, "file")} in ${opinion.seconds.toFixed(0)} s.`,
    notReviewed.length ? `Not reviewed: ${notReviewed.join(", ")}` : "",
  ]
    .filter(Boolean)
    .join(" ");

  return (
    <div className="max-w-[72ch] space-y-6">
      <p className="text-sm">
        {`Opinion of ${opinion.model} on ${opinion.runs_on}. It saw only the staged changes. It can be wrong.`}
      </p>

      {opinion.changes.length ? (
        <section aria-labelledby="review-changes" className="space-y-2">
          <h2 id="review-changes" className="text-sm font-semibold text-foreground">
            What changed — check that you meant each of these
          </h2>
          <ul className="space-y-3">
            {opinion.changes.map((line, index) => (
              <li key={index} className="text-sm">
                <Line line={line} opinion={opinion} root={root} />
              </li>
            ))}
          </ul>
        </section>
      ) : null}

      <section aria-labelledby="review-problems" className="space-y-2">
        {shown.length ? (
          <>
            <h2 id="review-problems" className="text-sm font-semibold text-foreground">
              {`Possible problems (${shown.length})`}
            </h2>
            <ul className="space-y-4">
              {shown.map((problem, index) => (
                <li key={index} className="text-sm">
                  <Problem problem={problem} opinion={opinion} root={root} />
                </li>
              ))}
            </ul>
          </>
        ) : (
          <>
            <h2 id="review-problems" className="text-sm font-semibold text-foreground">
              Possible problems
            </h2>
            <p className="text-sm">
              {opinion.problems.length
                ? "No possible problem survived the second look. That does not mean there is none."
                : unreadable.length
                  ? `The model gave no clear answer about problems in ${formatCount(unreadable.length, "file")}.`
                  : "The model reported no problem. That does not mean there is none."}
            </p>
          </>
        )}
        {rejected.length && !showRejected ? (
          <Button variant="secondary" size="sm" onClick={onShowRejected}>
            {`Show ${rejected.length} rejected`}
          </Button>
        ) : null}
        {unreadable.length ? (
          <p className="text-sm">
            {`No clear answer about problems in: ${unreadable.map((item) => item.path).join(", ")}`}
          </p>
        ) : null}
      </section>

      {footer ? <p className="text-xs text-muted-foreground">{footer}</p> : null}
    </div>
  );
}

const UNREADABLE = "the model's answer could not be read";

/** Plain text, with `backticked` code in a code element. The model's text is never HTML. */
function ModelText({ text }: { text: string }) {
  return (
    <>
      {text.split(/`([^`\n]+)`/).map((part, index) =>
        index % 2 ? (
          <code
            key={index}
            className="rounded-[var(--radius-sm)] bg-code-background px-1 font-mono text-[0.9em]"
          >
            {part}
          </code>
        ) : (
          part
        ),
      )}
    </>
  );
}

type Place = {
  path: string | null;
  start: number;
  end: number;
  removed: boolean;
  /** Some cited excerpt of this place differs from the working copy. */
  changed: boolean;
};

/** One place per run of touching excerpts of the same file and kind, as the command prints them. */
function placesOf(labels: string[], opinion: ReviewOpinion): Place[] {
  const changed = new Set(opinion.changed_in_working_copy);
  const runs = new Map<string, Place[]>();
  const hidden: Place[] = [];

  for (const label of labels) {
    const excerpt = opinion.excerpts[label];
    const span = excerpt && spanOf(excerpt);

    if (!excerpt || !span) {
      continue;
    }

    const place: Place = { path: excerpt.path, ...span, changed: changed.has(label) };

    if (excerpt.path === null) {
      hidden.push(place);
    } else {
      const key = `${place.removed ? "-" : "+"}${excerpt.path}`;
      runs.set(key, [...(runs.get(key) ?? []), place]);
    }
  }

  const places: Place[] = [];

  for (const spans of runs.values()) {
    const merged: Place[] = [];

    for (const span of [...spans].sort((a, b) => a.start - b.start)) {
      const last = merged[merged.length - 1];

      if (last && span.start <= last.end + 1) {
        last.end = Math.max(last.end, span.end);
        last.changed ||= span.changed;
      } else {
        merged.push({ ...span });
      }
    }

    places.push(...merged);
  }

  return [...places, ...hidden];
}

function spanOf(excerpt: ReviewExcerpt): Pick<Place, "start" | "end" | "removed"> | null {
  if (excerpt.start_line !== null && excerpt.end_line !== null) {
    return { start: excerpt.start_line, end: excerpt.end_line, removed: false };
  }

  if (excerpt.removed_start !== null && excerpt.removed_end !== null) {
    return { start: excerpt.removed_start, end: excerpt.removed_end, removed: true };
  }

  return null;
}

function rangeText(place: Place): string {
  const lines = place.start === place.end ? `${place.start}` : `${place.start}-${place.end}`;

  return `${place.path}:${lines}`;
}

function Line({ line, opinion, root }: { line: OpinionLine; opinion: ReviewOpinion; root: string }) {
  const openFile = useUiStore((state) => state.openFile);
  const places = line.status === "cited" ? placesOf(line.labels, opinion) : [];

  return (
    <>
      <Where places={places} root={root} openFile={openFile} unverified={line} />
      <span className="text-foreground">
        {" "}
        <ModelText text={line.text} />
      </span>
      <ShowChange labels={line.labels} opinion={opinion} />
    </>
  );
}

function Problem({ problem, opinion, root }: { problem: OpinionProblem; opinion: ReviewOpinion; root: string }) {
  const openFile = useUiStore((state) => state.openFile);
  const places = problem.status === "cited" ? placesOf(problem.labels, opinion) : [];
  const note =
    problem.second_look === "not checked again"
      ? " (not checked a second time)"
      : problem.second_look === "rejected"
        ? " (rejected in the second look)"
        : "";

  return (
    <>
      <p>
        <Where places={places} root={root} openFile={openFile} unverified={problem} />
        <span className="text-foreground">
          <ModelText text={problem.text} />
        </span>
        {note ? <span className="text-muted-foreground">{note}</span> : null}
      </p>
      <p className="mt-1 pl-4 text-muted-foreground">
        Fails when: <ModelText text={problem.fails_when} />
      </p>
      {problem.second_look !== "not checked again" ? (
        <p className="pl-4 text-muted-foreground">
          {`Second look: ${problem.second_look}. `}
          <ModelText text={problem.explanation} />
        </p>
      ) : null}
      <div className="pl-4">
        <ShowChange labels={problem.labels} opinion={opinion} />
      </div>
    </>
  );
}

/** The places a sentence cites as buttons; a sentence with none is marked unverified. */
function Where({
  places,
  root,
  openFile,
  unverified,
}: {
  places: Place[];
  root: string;
  openFile: ReturnType<typeof useUiStore.getState>["openFile"];
  unverified: OpinionLine;
}) {
  if (!places.length) {
    return <UnverifiedMark claim={unverified} />;
  }

  return (
    <>
      {places.map((place, index) => {
        const path = place.path;

        if (path === null) {
          return (
            <span key={index} className="mx-0.5 font-mono text-xs text-muted-foreground">
              path hidden
            </span>
          );
        }

        if (place.removed) {
          return (
            <span key={index} className="mx-0.5 font-mono text-xs text-muted-foreground">
              {`${rangeText(place)} (removed)`}
            </span>
          );
        }

        return (
          <RangeButton
            key={index}
            range={{ path, start: place.start, end: place.end }}
            label={rangeText(place)}
            stale={place.changed}
            onOpen={() =>
              openFile({
                rootDirectory: root,
                path,
                line: place.start,
                endLine: place.end > place.start ? place.end : null,
              })
            }
          />
        );
      })}
    </>
  );
}

/** Opens the excerpts a sentence cites, with each line's `+` or `-` as text and as a tint. */
function ShowChange({ labels, opinion }: { labels: string[]; opinion: ReviewOpinion }) {
  const [open, setOpen] = useState(false);
  const id = useId();
  const excerpts = labels.flatMap((label) => {
    const excerpt = opinion.excerpts[label];

    return excerpt ? [excerpt] : [];
  });

  if (!excerpts.length) {
    return null;
  }

  return (
    <div className="mt-1">
      <Button
        variant="ghost"
        size="sm"
        aria-expanded={open}
        aria-controls={id}
        onClick={() => setOpen((value) => !value)}
      >
        Show change
      </Button>
      {open ? (
        <div id={id} className="mt-1 space-y-2">
          {excerpts.map((excerpt) => (
            <div key={excerpt.label}>
              <p className="font-mono text-xs text-muted-foreground">{excerptPlace(excerpt)}</p>
              <ExcerptLines text={excerpt.text} />
            </div>
          ))}
        </div>
      ) : null}
    </div>
  );
}

function excerptPlace(excerpt: ReviewExcerpt): string {
  const span = spanOf(excerpt);

  if (excerpt.path === null || !span) {
    return "path hidden";
  }

  return `${rangeText({ ...span, path: excerpt.path, changed: false })}${span.removed ? " (removed)" : ""}`;
}

/**
 * The same tints as the diff in Editing. The mark stays in the text, so the
 * difference never rests on colour alone. Every line of an excerpt starts with
 * its mark, so a removed line that begins with dashes is still a removed line.
 */
function ExcerptLines({ text }: { text: string }) {
  return (
    <pre className="max-h-[480px] overflow-auto rounded-[var(--radius-sm)] border border-border bg-code-background p-3 font-mono text-xs leading-relaxed">
      {text.split("\n").map((row, index) => (
        <div
          key={index}
          className={cn(
            "whitespace-pre-wrap break-all",
            row.startsWith("+")
              ? "bg-diff-add/20 text-foreground"
              : row.startsWith("-")
                ? "bg-diff-remove/20 text-foreground"
                : "text-foreground",
          )}
        >
          {row || " "}
        </div>
      ))}
    </pre>
  );
}
