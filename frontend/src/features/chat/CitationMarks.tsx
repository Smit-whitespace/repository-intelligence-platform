import { TriangleAlert } from "lucide-react";
import type { ReactNode } from "react";
import type { AnswerCitations, CitedExcerpt, Claim } from "@/types/api";
import { groupLabels, lineRange } from "./citations";

/** What a reader can do with a range of lines: open it in the code panel. */
type Range = { path: string; start: number; end: number };

const STALE_NOTE = ". These lines no longer match the file.";

const REASON_TIPS: Record<NonNullable<Claim["reason"]>, string> = {
  missing: "No citation for this sentence.",
  too_broad: "Cites too much code to check quickly.",
  stale: "The cited lines no longer match the file.",
  unknown: "Cites code the model was not shown.",
};

function describe(range: Range): string {
  const lines = range.start === range.end ? `line ${range.start}` : `lines ${range.start} to ${range.end}`;

  return `Open ${range.path}, ${lines}`;
}

function baseName(path: string): string {
  return path.slice(path.lastIndexOf("/") + 1);
}

const BUTTON =
  "mx-0.5 inline-flex items-center gap-1 rounded-[var(--radius-sm)] border border-border bg-code-background px-1.5 py-0.5 align-baseline font-mono text-[0.8em] leading-tight text-foreground transition-colors hover:bg-muted focus:outline-none focus-visible:ring-2 focus-visible:ring-focus";

/** A button that opens `range` in the code panel. */
export function RangeButton({
  range,
  label,
  stale = false,
  onOpen,
}: {
  range: Range;
  /** The button text; defaults to `file.py:49`. */
  label?: string;
  stale?: boolean;
  onOpen: () => void;
}) {
  const name = `${describe(range)}${stale ? STALE_NOTE : ""}`;

  return (
    <button type="button" title={name} aria-label={name} onClick={onOpen} className={BUTTON}>
      {label ?? `${baseName(range.path)}:${lineRange(range.start, range.end)}`}
      {stale ? <span className="font-sans text-warning">changed</span> : null}
    </button>
  );
}

function rangeOf(excerpt: CitedExcerpt): Range | null {
  if (excerpt.path == null || excerpt.start_line == null || excerpt.end_line == null) {
    return null;
  }

  return { path: excerpt.path, start: excerpt.start_line, end: excerpt.end_line };
}

/**
 * A label group such as `[E3]` or `[E3-E5]` as one button per label. Without
 * citations (still streaming, or never checked), for a group that cites too much,
 * and for a label that points at nothing, it stays as muted text.
 */
export function LabelGroup({
  group,
  citations,
  onOpenExcerpt,
}: {
  group: string;
  citations?: AnswerCitations;
  onOpenExcerpt?: (excerpt: CitedExcerpt) => void;
}): ReactNode {
  const labels = citations && onOpenExcerpt ? groupLabels(group) : null;

  if (!citations || !onOpenExcerpt || labels === null) {
    return <span className="text-muted-foreground">{group}</span>;
  }

  return labels.map((label) => {
    const excerpt = citations.excerpts[label];
    const range = excerpt && excerpt.status !== "unknown" ? rangeOf(excerpt) : null;

    return excerpt && range ? (
      <RangeButton
        key={label}
        range={range}
        stale={excerpt.status === "stale"}
        onOpen={() => onOpenExcerpt(excerpt)}
      />
    ) : (
      <span key={label} className="text-muted-foreground">{`[${label}]`}</span>
    );
  });
}

/** The marker after a claim without a valid citation: icon and word, never colour alone. */
export function UnverifiedMark({ claim }: { claim: Claim | undefined }) {
  const tip = claim?.reason ? REASON_TIPS[claim.reason] : REASON_TIPS.missing;

  return (
    <span
      tabIndex={0}
      title={tip}
      aria-label={`unverified: ${tip}`}
      className="mx-1 inline-flex items-center gap-1 rounded-[var(--radius-sm)] align-baseline font-sans text-xs text-warning focus:outline-none focus-visible:ring-2 focus-visible:ring-focus"
    >
      <TriangleAlert className="h-3 w-3" aria-hidden="true" />
      unverified
    </span>
  );
}
