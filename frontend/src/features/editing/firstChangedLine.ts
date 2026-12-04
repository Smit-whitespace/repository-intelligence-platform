const HUNK_HEADER = /^@@ -\d+(?:,\d+)? \+(\d+)(?:,\d+)? @@/m;

/** New-file start line of the first hunk in a unified diff, or null. */
export function firstChangedLine(diff: string): number | null {
  const match = HUNK_HEADER.exec(diff);
  return match ? Number(match[1]) : null;
}
