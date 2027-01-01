import { useId, useRef, useState, type ReactNode } from "react";
import { ApiErrorState } from "@/components/common/ApiErrorState";
import { EmptyState } from "@/components/common/EmptyState";
import { LoadingState } from "@/components/common/LoadingState";
import { Button } from "@/components/ui/Button";
import { Label, Select } from "@/components/ui/Field";
import { ApiError } from "@/lib/api/errors";
import { useFileGraph } from "@/lib/api/queries";
import { cn } from "@/lib/utils/cn";
import type { CodeTarget } from "@/stores/uiStore";
import type { FileGraph, GraphPlace } from "@/types/api";

/** The backend names at most this many files and imports it did not follow. */
const MOST_NOT_READ = 20;

type OpenPlace = (path: string, line: number | null) => void;

type GraphViewProps = {
  target: CodeTarget;
  /** The function or class both lists are about; null for the whole file. */
  name: string | null;
  onPick: (name: string | null) => void;
  onOpen: OpenPlace;
};

/**
 * What uses the code panel's file, and what it uses. The graph can miss uses,
 * so nothing here says that there are none.
 */
export function GraphView({ target, name, onPick, onOpen }: GraphViewProps) {
  const graph = useFileGraph(target, name);
  // Kept while another name loads, so the picker stays and keeps the focus.
  const [definitions, setDefinitions] = useState<string[]>([]);
  if (graph.data && graph.data.definitions !== definitions) {
    setDefinitions(graph.data.definitions);
  }
  // Opened with a picked name, it may not know the definitions yet when that name is dropped.
  const [openedWithName] = useState(name !== null);
  const viewRef = useRef<HTMLDivElement>(null);
  // An error first: after a failed refresh the older answer is still there.
  const data = graph.isError ? undefined : graph.data;

  // What the answer on the screen lacks for now. Only reading is asked about again by itself.
  const unsettled = data?.reading
    ? stillReading(data.files_missing)
    : data?.outdated
      ? "RIP has not finished reading the files again. This may be from before your last edit."
      : null;
  const loading = graph.isFetching && !(data && !data.outdated);

  // The pressed button goes away with a new answer: the focus waits here for it.
  const waitForAnswer = (action: () => void) => {
    viewRef.current?.focus();
    action();
  };

  const askAgain = (label: string) => (
    <Button
      variant="secondary"
      size="sm"
      // Not `disabled`, which would drop the focus.
      aria-disabled={graph.isFetching}
      className="aria-disabled:opacity-50"
      onClick={() => {
        if (!graph.isFetching) waitForAnswer(() => void graph.refetch());
      }}
    >
      {label}
    </Button>
  );

  return (
    <div
      ref={viewRef}
      role="group"
      aria-label="Graph"
      tabIndex={-1}
      className="relative min-h-0 flex-1 space-y-5 overflow-y-auto p-3 text-sm text-foreground focus:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-focus"
    >
      {(definitions.length > 0 || name !== null || openedWithName) && (
        <NamePicker definitions={definitions} name={name} onPick={onPick} />
      )}
      {/* Always there, so that a screen reader follows its text. Loading and errors are drawn below. */}
      <p role="status" className={unsettled ? "text-warning" : "sr-only"}>
        {loading ? "Loading the graph." : graph.isError ? errorText(graph.error) : unsettled}
      </p>
      {data?.outdated && !data.reading && askAgain("Look again")}
      {graph.isError ? (
        <div className="space-y-3">
          <ApiErrorState error={graph.error} />
          <div className="flex flex-wrap justify-center gap-2">
            {askAgain("Try again")}
            {/* After an edit the picked name may be gone for good. */}
            {name !== null && (
              <Button variant="secondary" size="sm" onClick={() => waitForAnswer(() => onPick(null))}>
                Show whole file
              </Button>
            )}
          </div>
        </div>
      ) : data ? (
        <Answer graph={data} onOpen={onOpen} />
      ) : (
        <div aria-hidden="true">
          <LoadingState label="Loading graph" />
        </div>
      )}
    </div>
  );
}

function counted(count: number, one: string, many: string): string {
  return `${count} ${count === 1 ? one : many}`;
}

function stillReading(filesMissing: number): string {
  // At the last step every file is read, but not yet joined.
  if (filesMissing === 0) return "Reading the project.";
  return `Reading the project: ${counted(filesMissing, "file", "files")} to go.`;
}

function errorText(error: unknown): string {
  return `The graph could not be loaded.${error instanceof ApiError ? ` ${error.message}` : ""}`;
}

function NamePicker({
  definitions,
  name,
  onPick,
}: {
  definitions: string[];
  name: string | null;
  onPick: (name: string | null) => void;
}) {
  const id = useId();
  // A name that an edit removed stays listed while it is the picked one.
  const names = name === null || definitions.includes(name) ? definitions : [name, ...definitions];

  return (
    <div className="flex items-center gap-2">
      <Label htmlFor={id}>Show</Label>
      <Select
        id={id}
        value={name ?? ""}
        onChange={(event) => onPick(event.target.value || null)}
        className="min-w-0 flex-1"
      >
        <option value="">Whole file</option>
        {names.map((definition) => (
          <option key={definition} value={definition}>
            {definition}
          </option>
        ))}
      </Select>
    </div>
  );
}

function Answer({ graph, onOpen }: { graph: FileGraph; onOpen: OpenPlace }) {
  if (graph.language === null) {
    return (
      <EmptyState
        title="This language is not covered"
        description="RIP follows uses in Python, TypeScript and JavaScript files only."
      />
    );
  }

  const unread = graph.not_read.length;

  return (
    <>
      {!graph.complete && !graph.reading && (
        <p className="text-warning">
          RIP did not read all files of this project, so uses in the other files are missing here.
        </p>
      )}
      {graph.partly_read && (
        <p className="text-warning">
          RIP could not read all of this file, so uses may be missing from both lists.
        </p>
      )}
      <UsedBy graph={graph} onOpen={onOpen} />
      <Uses graph={graph} onOpen={onOpen} />
      <div className="space-y-2 border-t border-border pt-3 text-xs text-muted-foreground">
        {graph.truncated && (
          <p>There is more than is listed: at most 200 places each way, and 1,000 names.</p>
        )}
        <p>{graph.note}</p>
        {unread > 0 && (
          <Fold
            summary={`Not read or not followed: ${unread}${unread >= MOST_NOT_READ ? " or more" : ""}`}
          >
            <ul className="space-y-1 break-anywhere font-mono">
              {graph.not_read.map((item) => (
                <li key={item}>{item}</li>
              ))}
            </ul>
          </Fold>
        )}
      </div>
    </>
  );
}

function UsedBy({ graph, onOpen }: { graph: FileGraph; onOpen: OpenPlace }) {
  const { code, tests } = split(graph.used_by);
  // Every line is a place; a file without one is listed too, so it counts.
  const places = code.reduce((sum, place) => sum + Math.max(1, place.lines.length), 0);
  const heading =
    places === 0
      ? "Used by"
      : `Used by ${atLeast(graph)}${counted(places, "place", "places")} (may be incomplete)`;

  return (
    <Section heading={heading}>
      {graph.called_by !== null && <p>{`Called by the framework (${graph.called_by}).`}</p>}
      {places > 0 ? (
        <PlaceList places={code} onOpen={onOpen} />
      ) : (
        graph.called_by === null && <NoneFound what="use" besidesTests={tests.length > 0} />
      )}
      <Tests graph={graph} places={tests} besidesCode={places > 0} onOpen={onOpen} />
    </Section>
  );
}

function Uses({ graph, onOpen }: { graph: FileGraph; onOpen: OpenPlace }) {
  // A method of a base class can be that of a fake in the tests.
  const { code, tests } = split(graph.uses);
  const heading =
    code.length === 0
      ? "Uses"
      : `Uses ${atLeast(graph)}${counted(code.length, "project file", "project files")}`;

  return (
    <Section heading={heading}>
      {code.length > 0 ? (
        // The lines are where the used definitions begin.
        <PlaceList places={code} ofUsed onOpen={onOpen} />
      ) : (
        <NoneFound what="use of other project code" besidesTests={tests.length > 0} />
      )}
      <Tests graph={graph} places={tests} besidesCode={code.length > 0} ofUsed onOpen={onOpen} />
    </Section>
  );
}

function split(places: GraphPlace[]): { code: GraphPlace[]; tests: GraphPlace[] } {
  return {
    code: places.filter((place) => !place.is_test),
    tests: places.filter((place) => place.is_test),
  };
}

function NoneFound({ what, besidesTests }: { what: string; besidesTests: boolean }) {
  return (
    <p>{`No ${what} found${besidesTests ? " outside tests" : ""}. That does not mean there is none.`}</p>
  );
}

/** The test files of a list, folded, as the count above leaves them out. */
function Tests({
  graph,
  places,
  besidesCode,
  ofUsed,
  onOpen,
}: {
  graph: FileGraph;
  places: GraphPlace[];
  besidesCode: boolean;
  ofUsed?: boolean;
  onOpen: OpenPlace;
}) {
  if (places.length === 0) return null;
  const count = `${atLeast(graph)}${counted(places.length, "file", "files")}`;
  return (
    <Fold summary={`Tests: ${count}${besidesCode ? " (not counted above)" : ""}`}>
      <PlaceList places={places} ofUsed={ofUsed} onOpen={onOpen} />
    </Fold>
  );
}

/** Lists that were cut do not know the whole number. */
function atLeast(graph: FileGraph): string {
  return graph.truncated ? "at least " : "";
}

/** Files with their lines and, if `ofUsed`, the names that are used of them. */
function PlaceList({
  places,
  ofUsed = false,
  onOpen,
}: {
  places: GraphPlace[];
  ofUsed?: boolean;
  onOpen: OpenPlace;
}) {
  return (
    <ul className="space-y-1.5">
      {places.map(({ path, lines, names }) => (
        <li key={path} className="flex flex-wrap items-baseline gap-x-2">
          {lines.length === 0 ? (
            <PlaceButton path={path} line={null} onOpen={onOpen} />
          ) : (
            <>
              <span className="min-w-0 break-anywhere font-mono text-xs">{path}</span>
              <span className="flex flex-wrap">
                {lines.map((line) => (
                  <PlaceButton key={line} path={path} line={line} onOpen={onOpen} />
                ))}
              </span>
            </>
          )}
          <Names names={names} ofUsed={ofUsed} />
        </li>
      ))}
    </ul>
  );
}

/** Under a used file its names. In both lists, a file without names was only imported. */
function Names({ names, ofUsed }: { names: string[]; ofUsed: boolean }) {
  const style = "w-full text-xs text-muted-foreground";
  if (names.length === 0) {
    return <span className={style}>{ofUsed ? "only imported" : "only imports it"}</span>;
  }
  return ofUsed ? (
    <span className={`${style} break-anywhere font-mono`}>{names.join(", ")}</span>
  ) : null;
}

/** Opens a file: at a line, whose number it shows, or from the top. */
function PlaceButton({
  path,
  line,
  onOpen,
}: {
  path: string;
  line: number | null;
  onOpen: OpenPlace;
}) {
  const name = line === null ? `Open ${path}` : `Open ${path} at line ${line}`;
  return (
    <button
      type="button"
      title={name}
      aria-label={name}
      onClick={() => onOpen(path, line)}
      className={cn(
        "min-h-6 min-w-6 rounded-[var(--radius-sm)] px-1 text-left font-mono text-xs text-accent break-anywhere hover:underline focus:outline-none focus-visible:ring-2 focus-visible:ring-focus",
        line === null && "-ml-1",
      )}
    >
      {line ?? path}
    </button>
  );
}

function Section({ heading, children }: { heading: string; children: ReactNode }) {
  const id = useId();
  return (
    <section aria-labelledby={id} className="space-y-2">
      <h2 id={id} className="text-sm font-semibold">
        {heading}
      </h2>
      {children}
    </section>
  );
}

function Fold({ summary, children }: { summary: string; children: ReactNode }) {
  return (
    <details>
      <summary className="w-fit cursor-pointer rounded-[var(--radius-sm)] text-muted-foreground hover:text-foreground focus:outline-none focus-visible:ring-2 focus-visible:ring-focus">
        {summary}
      </summary>
      <div className="mt-2">{children}</div>
    </details>
  );
}
