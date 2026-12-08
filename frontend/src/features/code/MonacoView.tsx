import { useEffect, useEffectEvent, useRef } from "react";
import { editor, followAppTheme, monoFontFamily, Range } from "./monacoSetup";
import { selectedTextDecorations } from "./monacoTheme";

export type Edge = "start" | "end";

export type MonacoViewProps = {
  /** The loaded lines, without a final line break. */
  value: string;
  /** The file line number of the first line of `value`. */
  firstLineNumber: number;
  /** The file line to centre and highlight on mount; null for none. */
  revealLine: number | null;
  /** The last file line of the highlight, from `revealLine`; null for one line. */
  revealEndLine: number | null;
  /** A Monaco language id; unknown ids show as plain text. */
  language: string;
  /** Scrolling came within EDGE_LINES of the first or last loaded line. */
  onNearEdge: (edge: Edge) => void;
};

/** How close to either end of the loaded lines scrolling asks for more. */
const EDGE_LINES = 50;

/**
 * The target line: the raised surface across the line and a bar beside its
 * number (token classes). Every syntax colour keeps AA contrast on the
 * raised surface; on an accent tint some do not in the light themes.
 */
const TARGET_LINE = {
  isWholeLine: true,
  className: "bg-surface-raised",
  linesDecorationsClassName: "border-l-2 border-accent",
};

/** Line numbers counted from the loaded window's first line, not from 1. */
function numberFrom(firstLineNumber: number) {
  return (line: number) => String(line + firstLineNumber - 1);
}

/**
 * A read-only Monaco editor over a window of a file's lines. The only
 * component that touches Monaco. CodePanel mounts a fresh one per file;
 * `value` and `firstLineNumber` change while it is mounted only when an
 * adjacent window is joined, and the same file line stays at the top.
 */
export default function MonacoView({
  value,
  firstLineNumber,
  revealLine,
  revealEndLine,
  language,
  onNearEdge,
}: MonacoViewProps) {
  const containerRef = useRef<HTMLDivElement>(null);
  const viewRef = useRef<editor.IStandaloneCodeEditor | null>(null);
  const targetRef = useRef<editor.IEditorDecorationsCollection | null>(null);
  /** What the editor shows now; null until the first content is set. */
  const shownRef = useRef<{ value: string; firstLineNumber: number } | null>(null);
  /** True while this component moves the content, so those scrolls are not the user's. */
  const syncingRef = useRef(false);
  const nearEdge = useEffectEvent(onNearEdge);

  useEffect(() => {
    const container = containerRef.current;
    if (!container) return;
    const stopFollowingTheme = followAppTheme();
    const view = editor.create(container, {
      value: "",
      readOnly: true,
      domReadOnly: true,
      automaticLayout: true,
      minimap: { enabled: false },
      scrollBeyondLastLine: false,
      renderLineHighlight: "none",
      // Word highlights are Monaco's grey, over the selection's own colours;
      // the other occurrences of selected text are marked by the selection highlight.
      occurrencesHighlight: "off",
      fontFamily: monoFontFamily(),
      fontSize: 13,
    });
    viewRef.current = view;
    targetRef.current = view.createDecorationsCollection();

    const selectedText = view.createDecorationsCollection();
    const selected = view.onDidChangeCursorSelection(() => {
      selectedText.set(selectedTextDecorations(view.getSelections() ?? []));
    });

    const scrolled = view.onDidScrollChange((event) => {
      const model = view.getModel();
      const visible = view.getVisibleRanges();
      if (!event.scrollTopChanged || syncingRef.current || !model || visible.length === 0) {
        return;
      }
      if (visible[0].startLineNumber - 1 < EDGE_LINES) {
        nearEdge("start");
      }
      if (model.getLineCount() - visible[visible.length - 1].endLineNumber < EDGE_LINES) {
        nearEdge("end");
      }
    });

    return () => {
      selected.dispose();
      scrolled.dispose();
      view.dispose();
      stopFollowingTheme();
      viewRef.current = null;
      targetRef.current = null;
      shownRef.current = null;
    };
  }, []);

  useEffect(() => {
    const model = viewRef.current?.getModel();
    if (model) editor.setModelLanguage(model, language);
  }, [language]);

  useEffect(() => {
    const view = viewRef.current;
    const model = view?.getModel();
    if (!view || !model) return;
    const shown = shownRef.current;
    const changed =
      shown === null || shown.value !== value || shown.firstLineNumber !== firstLineNumber;

    syncingRef.current = true;
    try {
      if (changed) {
        // Joining lines above or below keeps the same file line at the top:
        // note which one it is, and how far it is scrolled, before replacing.
        const top = view.getVisibleRanges()[0]?.startLineNumber ?? 1;
        const anchor =
          shown === null
            ? null
            : {
                fileLine: shown.firstLineNumber + top - 1,
                offset: view.getScrollTop() - view.getTopForLineNumber(top),
                scrollLeft: view.getScrollLeft(),
              };
        model.setValue(value);
        view.updateOptions({ lineNumbers: numberFrom(firstLineNumber) });
        if (anchor !== null) {
          const line = anchor.fileLine - firstLineNumber + 1;
          view.setScrollPosition(
            {
              scrollTop: view.getTopForLineNumber(line) + anchor.offset,
              scrollLeft: anchor.scrollLeft,
            },
            editor.ScrollType.Immediate,
          );
        }
        shownRef.current = { value, firstLineNumber };
      }

      // The target as lines of the editor: from revealLine to revealEndLine,
      // cut to the loaded lines. Empty when none of it is among them.
      const lineCount = model.getLineCount();
      const relative = revealLine === null ? null : revealLine - firstLineNumber + 1;
      const relativeEnd = revealEndLine === null ? relative : revealEndLine - firstLineNumber + 1;
      const first = relative === null ? null : Math.max(1, relative);
      const last = relativeEnd === null ? null : Math.min(lineCount, relativeEnd);
      const highlighted =
        first !== null && last !== null && first <= last ? { first, last } : null;
      targetRef.current?.set(
        highlighted === null
          ? []
          : [
              {
                range: new Range(highlighted.first, 1, highlighted.last, 1),
                options: TARGET_LINE,
              },
            ],
      );
      // The view centres on revealLine, when that line is among the loaded lines.
      if (shown === null && relative !== null && relative >= 1 && relative <= lineCount) {
        view.setPosition({ lineNumber: relative, column: 1 });
        view.revealLineInCenter(relative, editor.ScrollType.Immediate);
      }
    } finally {
      syncingRef.current = false;
    }
  }, [value, firstLineNumber, revealLine, revealEndLine]);

  return <div ref={containerRef} className="h-full w-full" />;
}
