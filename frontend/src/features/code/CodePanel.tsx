import { ExternalLink, Maximize2, Minimize2, X } from "lucide-react";
import { lazy, Suspense, useState } from "react";
import { ApiErrorState } from "@/components/common/ApiErrorState";
import { LoadingState } from "@/components/common/LoadingState";
import { Button, buttonVariants } from "@/components/ui/Button";
import { useFileWindow } from "@/lib/api/queries";
import { cn } from "@/lib/utils/cn";
import { useUiStore, type CodeTarget } from "@/stores/uiStore";
import {
  initialWindow,
  joinLines,
  nextWindow,
  previousWindow,
  type LoadedLines,
} from "./fileWindow";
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

/** The read-only file view on the right of the shell, opened through `openFile`. */
export function CodePanel() {
  const target = useUiStore((state) => state.codePanel);
  const maximized = useUiStore((state) => state.codePanelMaximized);
  const closeCodePanel = useUiStore((state) => state.closeCodePanel);
  const toggleMaximized = useUiStore((state) => state.toggleCodePanelMaximized);

  if (target === null) {
    return null;
  }

  return (
    <aside
      aria-label="Code panel"
      className={cn(
        "flex min-h-0 min-w-0 flex-col bg-surface",
        !maximized && "border-l border-border",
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
          href={vscodeLink(target.rootDirectory, target.path, target.line)}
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
      {/* A new target starts over: fresh window, fresh editor, target revealed. */}
      <CodeView
        key={`${target.rootDirectory}\n${target.path}\n${target.line ?? ""}`}
        target={target}
      />
    </aside>
  );
}

function CodeView({ target }: { target: CodeTarget }) {
  const [request, setRequest] = useState(() => initialWindow(target.line));
  const [loaded, setLoaded] = useState<LoadedLines | null>(null);
  const file = useFileWindow(target, request);

  // Join each window as it arrives, while rendering (React's pattern for
  // state that follows other values), so the editor never shows a gap.
  const joined = file.data ? joinLines(loaded, file.data) : loaded;
  if (joined !== loaded) {
    setLoaded(joined);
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
    return file.isError ? (
      <div className="p-4">
        <ApiErrorState error={file.error} />
      </div>
    ) : (
      <LoadingState label="Loading file" className="flex-1" />
    );
  }

  const partial = loaded.start > 1 || loaded.end < loaded.total;

  return (
    <>
      <div className="min-h-0 flex-1 bg-code-background">
        <Suspense fallback={<LoadingState label="Loading editor" className="h-full" />}>
          <MonacoView
            value={withoutFinalLineBreak(loaded.content)}
            firstLineNumber={loaded.start}
            revealLine={target.line}
            language={languageFor(target.path)}
            onNearEdge={loadAdjacent}
          />
        </Suspense>
      </div>
      {file.isError && (
        <div className="shrink-0 border-t border-border p-3">
          <ApiErrorState error={file.error} />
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
