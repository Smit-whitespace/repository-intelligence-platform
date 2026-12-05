const WINDOWS_DRIVE = /^[A-Za-z]:$/;

/**
 * A `vscode://file/<absolute path>:<line>` link, which opens the file in VS
 * Code (or Cursor). RIP never starts the editor itself: the browser hands
 * the link to whatever program the system has registered for it.
 *
 * The path uses `/` separators, a Windows drive stays as `A:`, a UNC path
 * (`\\host\share\...`) keeps its two leading slashes, and every other
 * segment is percent-encoded, so spaces and `#` survive.
 */
export function vscodeLink(
  rootDirectory: string,
  relativePath: string,
  line: number | null,
): string {
  const absolute = `${rootDirectory}/${relativePath}`.replace(/\\/g, "/");
  const segments = absolute.split("/").filter((segment) => segment !== "");
  const encoded = segments.map((segment, index) =>
    index === 0 && WINDOWS_DRIVE.test(segment) ? segment : encodeURIComponent(segment),
  );
  const prefix = absolute.startsWith("//") ? "vscode://file//" : "vscode://file/";
  const suffix = line === null ? "" : `:${line}`;
  return `${prefix}${encoded.join("/")}${suffix}`;
}
