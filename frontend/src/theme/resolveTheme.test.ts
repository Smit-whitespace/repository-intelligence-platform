import { describe, expect, it } from "vitest";
import { resolveTheme, type ResolvedTheme, type ThemeChoice } from "./resolveTheme";

describe("resolveTheme", () => {
  it.each<[ThemeChoice, boolean, ResolvedTheme]>([
    ["system", true, "workbench-dark"],
    ["system", false, "workbench-light"],
    ["paper", true, "paper"],
    ["instrument", false, "instrument"],
  ])("resolves %s with a dark system (%s) to %s", (choice, systemDark, expected) => {
    expect(resolveTheme(choice, systemDark)).toBe(expected);
  });
});
