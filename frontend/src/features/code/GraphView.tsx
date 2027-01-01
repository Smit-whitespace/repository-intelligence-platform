import { useId, useState, type ReactNode } from "react";
import { ApiErrorState } from "@/components/common/ApiErrorState";
import { EmptyState } from "@/components/common/EmptyState";
import { LoadingState } from "@/components/common/LoadingState";
import { Button } from "@/components/ui/Button";
import { Label, Select } from "@/components/ui/Field";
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
  // An error first: after a failed refresh the older answer is still there.
  const data = graph.isError ? undefined : graph.data;

  const reading = data && !data.complete ? stillReading(data.files_missing) : null;

  return (
    <div className="relative min-h-0 flex-1 space-y-5 overflow-y-auto p-3 text-sm text-foreground">
      {(definitions.length > 0 || name !== null) && (
        <NamePicker definitions={definitions} name={name} onPick={onPick} />
      )}
      {/* Always there, so that a screen reader follows its text. */}
      <p role="status" className={reading ? "text-warning" : "sr-only"}>
        {reading}
      </p>
      {graph.isError ? (
        <div className="space-y-3">
          <ApiErrorState error={graph.error} />
          <div className="flex flex-wrap justify-center gap-2">
            <Button
              variant="secondary"
              size="sm"
              disabled={graph.isFetching}
              onClick={() => void graph.refetch()}
            >
              Try again
            </Button>
            {/* After an edit the picked name may be gone for good. */}
            {name !== null && (
              <Button variant="secondary" size="sm" onClick={() => onPick(null)}>
                Show whole file
              </Button>
            )}
          </div>
        </div>
      ) : data ? (
        <Answer graph={data} onOpen={onOpen} />
      ) : (
        <LoadingState label="Loading graph" />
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
      {graph.partly_read && (
        <p className="text-warning">
          Only part of this file could be read, so uses may be missing from both lists.
        </p>
      )}
      <UsedBy graph={graph} onOpen={onOpen} />
      <Uses graph={graph} onOpen={onOpen} />
      <div className="space-y-2 border-t border-border pt-3 text-xs text-muted-foreground">
        {graph.truncated && <p>There are more: at most 200 places are listed each way.</p>}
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
  const code = graph.used_by.filter((place) => !place.is_test);
  const tests = graph.used_by.filter((place) => place.is_test);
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
        <UserList places={code} onOpen={onOpen} />
      ) : (
        graph.called_by === null && (
          <p>{`No use found${tests.length > 0 ? " outside tests" : ""}. That does not mean there is none.`}</p>
        )
      )}
      {tests.length > 0 && (
        <Fold
          summary={`Tests: ${atLeast(graph)}${counted(tests.length, "file", "files")}${
            places > 0 ? " (not counted above)" : ""
          }`}
        >
          <UserList places={tests} onOpen={onOpen} />
        </Fold>
      )}
    </Section>
  );
}

function Uses({ graph, onOpen }: { graph: FileGraph; onOpen: OpenPlace }) {
  const files = graph.uses.length;
  if (files === 0) {
    return (
      <Section heading="Uses">
        <p>No use of another project file found. That does not mean there is none.</p>
      </Section>
    );
  }
  return (
    <Section heading={`Uses ${atLeast(graph)}${counted(files, "project file", "project files")}`}>
      <ul className="space-y-1.5">
        {graph.uses.map((place) => (
          <li key={place.path}>
            <PlaceButton path={place.path} line={null} onOpen={onOpen} />
            <p className="break-anywhere font-mono text-xs text-muted-foreground">
              {place.names.join(", ")}
            </p>
          </li>
        ))}
      </ul>
    </Section>
  );
}

/** Lists that were cut do not know the whole number. */
function atLeast(graph: FileGraph): string {
  return graph.truncated ? "at least " : "";
}

/** The files that use something, each with the lines where they do. */
function UserList({ places, onOpen }: { places: GraphPlace[]; onOpen: OpenPlace }) {
  return (
    <ul className="space-y-1.5">
      {places.map(({ path, lines }) => (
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
        </li>
      ))}
    </ul>
  );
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
