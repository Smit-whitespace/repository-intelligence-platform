import { useId, useState } from "react";
import { EmptyState } from "@/components/common/EmptyState";
import { Button } from "@/components/ui/Button";
import { cn } from "@/lib/utils/cn";
import { formatCount } from "@/lib/utils/format";
import { useUiStore } from "@/stores/uiStore";
import type { OpinionLine, OpinionProblem, ReviewChecks, ReviewOpinion } from "@/types/api";
import { RangeButton, UnverifiedMark } from "../chat/CitationMarks";
import { excerptPlace, placesOf, rangeText, type Place } from "./places";

export function Opinion({
  opinion,
  checks,
  root,
  showProblems,
  onShowProblems,
}: {
  opinion: ReviewOpinion;
  checks: ReviewChecks | null;
  root: string;
  showProblems: boolean;
  onShowProblems: () => void;
}) {
  const unreadable = opinion.left_out.filter((item) => item.reason === UNREADABLE);
  const count = (look: OpinionProblem["second_look"]) =>
    opinion.problems.filter((problem) => problem.second_look === look).length;
  const shown = showProblems ? opinion.problems : [];
  const nothing =
    !opinion.files.length &&
    !opinion.changes.length &&
    !opinion.problems.length &&
    !unreadable.length;
  const notReviewed = opinion.left_out
    .filter((item) => item.reason !== UNREADABLE)
    .map((item) => `${item.path} (${item.reason})`);

  if (nothing) {
    // A check that did not run had something to look at, and its count may be missing.
    const staged =
      (checks?.checked_files ?? 0) > 0 ||
      (checks?.not_run.length ?? 0) > 0 ||
      opinion.left_out.length > 0;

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
            {opinion.problems.length ? (
              <>
                {/* Many correct changes drew a problem in RIP's own measurement. */}
                <p className="text-sm">
                  Possible problems are hidden by default: in RIP&apos;s tests the model raised
                  them on many correct changes too.
                </p>
                <p className="text-sm">
                  {`The model raised ${formatCount(opinion.problems.length, "possible problem")}: ${count("confirmed")} confirmed by its second look, ${count("rejected")} rejected, ${count("not checked again")} not checked.`}
                </p>
                <Button variant="secondary" size="sm" onClick={onShowProblems}>
                  {`Show ${formatCount(opinion.problems.length, "possible problem")}`}
                </Button>
              </>
            ) : (
              <p className="text-sm">
                {unreadable.length
                  ? `The model gave no clear answer about problems in ${formatCount(unreadable.length, "file")}.`
                  : "The model reported no problem. That does not mean there is none."}
              </p>
            )}
          </>
        )}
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

/**
 * `LeftOutReason.UNREADABLE` of the backend. The page tells "no clear answer"
 * from "no problem" by it, so `backend/tests/review/test_left_out_reasons.py`
 * pins the value.
 */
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
        aria-controls={open ? id : undefined}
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
