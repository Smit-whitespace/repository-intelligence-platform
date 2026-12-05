import { describe, expect, it } from "vitest";
import { vscodeLink } from "./vscodeLink";

describe("vscodeLink", () => {
  it("keeps a Windows drive and turns backslashes into slashes", () => {
    expect(vscodeLink("A:\\repo", "src/app.ts", 12)).toBe(
      "vscode://file/A:/repo/src/app.ts:12",
    );
  });

  it("encodes spaces and # in a POSIX path, and leaves out a missing line", () => {
    expect(vscodeLink("/home/u/my repo", "a#b.ts", null)).toBe(
      "vscode://file/home/u/my%20repo/a%23b.ts",
    );
  });

  it("keeps the two leading slashes of a UNC path", () => {
    expect(vscodeLink("\\\\wsl.localhost\\Ubuntu\\home\\u\\repo", "src/a.ts", 4)).toBe(
      "vscode://file//wsl.localhost/Ubuntu/home/u/repo/src/a.ts:4",
    );
  });

  it("encodes each segment of a Windows path with spaces", () => {
    expect(vscodeLink("C:\\Work Dir\\x", "docs/read me.md", 3)).toBe(
      "vscode://file/C:/Work%20Dir/x/docs/read%20me.md:3",
    );
  });
});
