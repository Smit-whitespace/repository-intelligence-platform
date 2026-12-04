import { describe, expect, it } from "vitest";
import { firstChangedLine } from "./firstChangedLine";

describe("firstChangedLine", () => {
  it("returns the new-file start of the first hunk", () => {
    expect(firstChangedLine("@@ -10,3 +12,4 @@\n x")).toBe(12);
  });

  it("skips file headers and handles hunks without a count", () => {
    expect(firstChangedLine("--- a\n+++ b\n@@ -0,0 +1 @@\n+x")).toBe(1);
  });

  it("returns null without a hunk header", () => {
    expect(firstChangedLine("")).toBeNull();
  });
});
