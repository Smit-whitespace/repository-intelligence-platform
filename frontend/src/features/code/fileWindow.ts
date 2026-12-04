import type { FileContent } from "@/types/api";

/** The most lines `GET /workspace/file` returns in one call. */
export const WINDOW_LINES = 2000;

/** A range of file lines, 1-based and inclusive. */
export type LineWindow = { start: number; end: number };

/** The lines the panel holds: one or more joined windows. */
export type LoadedLines = LineWindow & { total: number; content: string };

/** The first window: from the top, or with the target line in its middle. */
export function initialWindow(line: number | null): LineWindow {
  if (line === null) {
    return { start: 1, end: WINDOW_LINES };
  }
  const start = Math.max(1, line - (WINDOW_LINES / 2 - 1));
  return { start, end: start + WINDOW_LINES - 1 };
}

/** The window after the loaded lines; null when they reach the end. */
export function nextWindow(loaded: LineWindow, total: number): LineWindow | null {
  if (loaded.end >= total) {
    return null;
  }
  return { start: loaded.end + 1, end: loaded.end + WINDOW_LINES };
}

/** The window before the loaded lines; null when they start at the top. */
export function previousWindow(loaded: LineWindow): LineWindow | null {
  if (loaded.start === 1) {
    return null;
  }
  return { start: Math.max(1, loaded.start - WINDOW_LINES), end: loaded.start - 1 };
}

/**
 * Adds a window that arrived to the loaded lines. Returns `loaded` itself
 * when it already holds those lines, so a caller can tell nothing changed.
 * Each line keeps its line ending, so windows join by plain concatenation.
 */
export function joinLines(loaded: LoadedLines | null, file: FileContent): LoadedLines {
  const arrived: LoadedLines = {
    start: file.start_line,
    end: file.end_line,
    total: file.total_lines,
    content: file.content,
  };
  if (loaded === null) {
    return arrived;
  }
  if (arrived.start >= loaded.start && arrived.end <= loaded.end) {
    return loaded;
  }
  if (arrived.end === loaded.start - 1) {
    return { ...loaded, start: arrived.start, total: arrived.total, content: arrived.content + loaded.content };
  }
  if (arrived.start === loaded.end + 1) {
    return { ...loaded, end: arrived.end, total: arrived.total, content: loaded.content + arrived.content };
  }
  // Not next to the loaded lines (the file changed under the panel): show it alone.
  return arrived;
}
