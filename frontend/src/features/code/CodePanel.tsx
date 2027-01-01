import { ExternalLink, Maximize2, Minimize2, X } from "lucide-react";
import {
  Component,
  lazy,
  Suspense,
  useRef,
  useState,
  type KeyboardEvent,
  type ReactNode,
  type RefObject,
} from "react";
import { ApiErrorState } from "@/components/common/ApiErrorState";
import { EmptyState } from "@/components/common/EmptyState";
import { LoadingState } from "@/components/common/LoadingState";
import { Button, buttonVariants } from "@/components/ui/Button";
import { ApiError } from "@/lib/api/errors";
import { useFileWindow } from "@/lib/api/queries";
import { cn } from "@/lib/utils/cn";
import { useUiStore, type CodePanelTab, type CodeTarget } from "@/stores/uiStore";
import {
  initialWindow,
  joinLines,
  nextWindow,
  previousWindow,
  type LoadedLines,
} from "./fileWindow";
import { GraphView } from "./GraphView";
import type { Edge } from "./MonacoView";
import { vscodeLink } from "./vscodeLink";

// Monaco is large: it loads with the first file shown, in its own chunk.
const MonacoView = lazy(() => import("./MonacoView"));

/**
 * Extension to Monaco language id. Each id needs its grammar imported in
 * monacoSetup.ts. Monaco's JSON support needs the JSON worker, which is
 * left out, so JSON is coloured as JavaScript; there is no TOML grammar,
 * so TOML uses INI's (sections, keys, comments).
 */
const LANGUAGES = new Map<string, string>([
  ["py", "python"],
  ["ts", "typescript"],
  ["tsx", "typescript"],
  ["js", "javascript"],
  ["jsx", "javascript"],
  ["json", "javascript"],
  ["md", "markdown"],
  ["css", "css"],
  ["html", "html"],
  ["yml", "yaml"],
  ["yaml", "yaml"],
  ["toml", "ini"],
  ["sh", "shell"],
  ["go", "go"],
  ["rs", "rust"],
  ["java", "java"],
  ["cs", "csharp"],
  ["sql", "sql"],
]);

function languageFor(path: string): string {
  const name = path.slice(path.lastIndexOf("/") + 1);
  const dot = name.lastIndexOf(".");
  if (dot <= 0) return "plaintext";
  return LANGUAGES.get(name.slice(dot + 1).toLowerCase()) ?? "plaintext";
}

/** Monaco shows a final line break as one more, empty, numbered line. */
function withoutFinalLineBreak(content: string): string {
  return content.replace(/(\r\n|\r|\n)$/, "");
}

/** The target's line, with a line before the first (0 for a change at the top) as line 1. */
function targetLine(target: CodeTarget): number | null {
  return target.line === null ? null : Math.max(1, target.line);
}

/**
 * The range's last line, or null when there is no range: no end line, no
 * start line, or an end line before the start. Shares targetLine's floor of 1.
 */
function targetEndLine(target: CodeTarget): number | null {
  const endLine = target.endLine ?? null;
  if (endLine === null || target.line === null || endLine < target.line) return null;
  return Math.max(1, endLine);
}

const TABS: { id: CodePanelTab; label: string }[] = [
  { id: "code", label: "Code" },
  { id: "graph", label: "Graph" },
];

const tabId = (tab: CodePanelTab) => `code-panel-tab-${tab}`;
const viewId = (tab: CodePanelTab) => `code-panel-view-${tab}`;

type CodePanelProps = {
  /** Placement in the shell's grid. */
  className?: string;
};

/**
 * The read-only file view on the right of the shell, opened through
 * `openFile`: the file's code, and in a second tab what uses it.
 */
export function CodePanel({ className }: CodePanelProps) {
  const target = useUiStore((state) => state.codePanel);
  const openCount = useUiStore((state) => state.codePanelOpenCount);
  const maximized = useUiStore((state) => state.codePanelMaximized);
  const closeCodePanel = useUiStore((state) => state.closeCodePanel);
  const toggleMaximized = useUiStore((state) => state.toggleCodePanelMaximized);
  const openFile = useUiStore((state) => state.openFile);
  const codeTabRef = useRef<HTMLButtonElement>(null);

  if (target === null) {
    return null;
  }

  return (
    <aside
      aria-label="Code panel"
      className={cn(
        "flex min-h-0 min-w-0 flex-col bg-surface",
        !maximized && "border-l border-border",
        className,
      )}
    >
      <header className="flex shrink-0 items-center gap-1 border-b border-border py-1 pl-3 pr-1">
        {/* Right-to-left, so a long path loses its start, not the file name. */}
        <span
          dir="rtl"
          title={target.path}
          className="min-w-0 flex-1 truncate text-left font-mono text-xs text-foreground"
        >
          <span dir="ltr">{target.path}</span>
        </span>
        <a
          href={vscodeLink(target.rootDirectory, target.path, targetLine(target))}
          className={buttonVariants({ variant: "ghost", size: "sm" })}
        >
          <ExternalLink className="h-3.5 w-3.5" aria-hidden="true" />
          Open in editor
        </a>
        <Button
          variant="ghost"
          size="icon"
          aria-label="Maximize code panel"
          aria-pressed={maximized}
          title={maximized ? "Restore" : "Maximize"}
          onClick={toggleMaximized}
        >
          {maximized ? (
            <Minimize2 className="h-4 w-4" aria-hidden="true" />
          ) : (
            <Maximize2 className="h-4 w-4" aria-hidden="true" />
          )}
        </Button>
        <Button
          variant="ghost"
          size="icon"
          aria-label="Close code panel"
          title="Close"
          onClick={closeCodePanel}
        >
          <X className="h-4 w-4" aria-hidden="true" />
        </Button>
      </header>
      <Tabs codeTabRef={codeTabRef} />
      {/* Both views share one cell: the code keeps its size, so its scroll position, while hidden. */}
      <div className="grid min-h-0 flex-1 grid-cols-[minmax(0,1fr)] grid-rows-[minmax(0,1fr)]">
        <TabView tab="code">
          {/* Every opening starts over, the same file included: read from disk, target revealed. */}
          <CodeView key={openCount} target={target} />
        </TabView>
        <TabView tab="graph">
          <GraphTab
            key={`${target.rootDirectory}\n${target.path}`}
            target={target}
            onOpen={(path, line) => {
              openFile({ rootDirectory: target.rootDirectory, path, line });
              // The button that was pressed goes away with the graph.
              codeTabRef.current?.focus();
            }}
          />
        </TabView>
      </div>
    </aside>
  );
}

/**
 * Keeps the picked function or class over a look at the code; keyed by file,
 * so another file starts whole. The graph is there only while it is shown, so
 * the backend is not asked for a hidden one.
 */
function GraphTab({
  target,
  onOpen,
}: {
  target: CodeTarget;
  onOpen: (path: string, line: number | null) => void;
}) {
  const shown = useUiStore((state) => state.codePanelTab === "graph");
  const [name, setName] = useState<string | null>(null);
  return shown ? <GraphView target={target} name={name} onPick={setName} onOpen={onOpen} /> : null;
}

function Tabs({ codeTabRef }: { codeTabRef: RefObject<HTMLButtonElement | null> }) {
  const shown = useUiStore((state) => state.codePanelTab);
  const showTab = useUiStore((state) => state.showCodePanelTab);
  const graphTabRef = useRef<HTMLButtonElement>(null);
  const refs = { code: codeTabRef, graph: graphTabRef };

  const onKeyDown = (event: KeyboardEvent) => {
    // Alt and an arrow is the browser's back or forward.
    if (event.altKey || event.ctrlKey || event.metaKey) return;
    let next: CodePanelTab;
    if (event.key === "Home") next = "code";
    else if (event.key === "End") next = "graph";
    // With two tabs, the one on the left and the one on the right are the same.
    else if (event.key === "ArrowLeft" || event.key === "ArrowRight") {
      next = shown === "code" ? "graph" : "code";
    } else return;
    event.preventDefault();
    showTab(next);
    refs[next].current?.focus();
  };

  return (
    <div
      role="tablist"
      aria-label="Code panel views"
      onKeyDown={onKeyDown}
      className="flex shrink-0 border-b border-border px-1"
    >
      {TABS.map(({ id, label }) => (
        <button
          key={id}
          ref={refs[id]}
          type="button"
          role="tab"
          id={tabId(id)}
          aria-selected={shown === id}
          aria-controls={viewId(id)}
          tabIndex={shown === id ? 0 : -1}
          onClick={() => showTab(id)}
          className={cn(
            "-mb-px border-b-2 px-3 py-1.5 text-xs font-medium transition-colors focus:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-focus",
            shown === id
              ? "border-accent text-foreground"
              : "border-transparent text-muted-foreground hover:text-foreground",
          )}
        >
          {label}
        </button>
      ))}
    </div>
  );
}

/**
 * One tab's view. Hidden it is invisible, not gone, as the screen under a
 * maximized panel is; and transparent, as Monaco keeps its scrollbars visible.
 */
function TabView({ tab, children }: { tab: CodePanelTab; children: ReactNode }) {
  const shown = useUiStore((state) => state.codePanelTab === tab);
  return (
    <div
      role="tabpanel"
      id={viewId(tab)}
      aria-labelledby={tabId(tab)}
      inert={!shown}
      className={cn("col-start-1 row-start-1 flex min-h-0 min-w-0 flex-col", !shown && "invisible opacity-0")}
    >
      {children}
    </div>
  );
}

/** Keeps a failing editor (its chunk missing after a rebuild, or Monaco throwing) inside the panel. */
class CodeViewBoundary extends Component<{ children: ReactNode }, { failed: boolean }> {
  state = { failed: false };

  static getDerivedStateFromError() {
    return { failed: true };
  }

  render() {
    if (this.state.failed) {
      return (
        <div className="p-4">
          <EmptyState
            className="border-danger/40"
            title="The code view could not be shown"
            description="Reload the page to try again."
          />
        </div>
      );
    }
    return this.props.children;
  }
}

function CodeView({ target }: { target: CodeTarget }) {
  const line = targetLine(target);
  const endLine = targetEndLine(target);
  const [request, setRequest] = useState(() => initialWindow(line));
  const [loaded, setLoaded] = useState<LoadedLines | null>(null);
  const file = useFileWindow(target, request);
  // Only what this view read itself: a result cached by an earlier view of
  // the same lines may predate a change to the file.
  const data = file.isFetchedAfterMount ? file.data : undefined;
  const error = file.isFetchedAfterMount ? file.error : null;

  // Join each window as it arrives, while rendering (React's pattern for
  // state that follows other values), so the editor never shows a gap.
  const joined = data ? joinLines(loaded, data) : loaded;
  if (joined !== loaded) {
    setLoaded(joined);
  }

  // A line past the end (the file may have shrunk since the line was taken)
  // makes the backend refuse the first window: show the file from the top.
  if (loaded === null && request.start > 1 && error instanceof ApiError && error.status === 400) {
    setRequest(initialWindow(null));
  }

  const loadAdjacent = (edge: Edge) => {
    if (loaded === null || file.isFetching) return;
    const adjacent =
      edge === "start" ? previousWindow(loaded) : nextWindow(loaded, loaded.total);
    // The request is only ever outside the loaded lines when it failed:
    // do not ask again on every scroll.
    if (adjacent && (adjacent.start !== request.start || adjacent.end !== request.end)) {
      setRequest(adjacent);
    }
  };

  if (loaded === null) {
    return error ? (
      <div className="p-4">
        <ApiErrorState error={error} />
      </div>
    ) : (
      <LoadingState label="Loading file" className="flex-1" />
    );
  }

  const partial = loaded.start > 1 || loaded.end < loaded.total;

  return (
    <>
      <div className="min-h-0 flex-1 bg-code-background">
        <CodeViewBoundary>
          <Suspense fallback={<LoadingState label="Loading editor" className="h-full" />}>
            <MonacoView
              value={withoutFinalLineBreak(loaded.content)}
              firstLineNumber={loaded.start}
              revealLine={line}
              revealEndLine={endLine}
              language={languageFor(target.path)}
              onNearEdge={loadAdjacent}
            />
          </Suspense>
        </CodeViewBoundary>
      </div>
      {error && (
        <div className="shrink-0 border-t border-border p-3">
          <ApiErrorState error={error} />
        </div>
      )}
      {partial && (
        <p className="shrink-0 border-t border-border px-3 py-1.5 font-mono text-xs text-muted-foreground">
          <span>{`Lines ${loaded.start}–${loaded.end} of ${loaded.total}`}</span>
          {file.isFetching && <span> · loading more</span>}
        </p>
      )}
    </>
  );
}
