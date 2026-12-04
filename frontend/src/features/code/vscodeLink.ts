const WINDOWS_DRIVE = /^[A-Za-z]:$/;

/**
 * A `vscode://file/<absolute path>:<line>` link, which opens the file in VS
 * Code (or Cursor). RIP never starts the editor itself: the browser hands
 * the link to whatever program the system has registered for it.
 *
 * The path uses `/` separators, a Windows drive stays as `A:`, and every
 * other segment is percent-encoded, so spaces and `#` survive.
 */
export function vscodeLink(
  rootDirectory: string,
  relativePath: string,
  line: number | null,
): string {
  const segments = `${rootDirectory}/${relativePath}`
    .replace(/\\/g, "/")
    .split("/")
    .filter((segment) => segment !== "");
  const encoded = segments.map((segment, index) =>
    index === 0 && WINDOWS_DRIVE.test(segment) ? segment : encodeURIComponent(segment),
  );
  const suffix = line === null ? "" : `:${line}`;
  return `vscode://file/${encoded.join("/")}${suffix}`;
}
