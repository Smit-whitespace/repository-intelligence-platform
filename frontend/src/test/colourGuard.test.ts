import { describe, expect, it } from "vitest";
import { findHardcodedColours } from "./colourGuard";

describe("findHardcodedColours", () => {
  it.each([
    'className="bg-[#0A0F1E]"',
    'color: "#fff"',
    '"rgba(255,255,255,0.06)"',
    '"bg-gradient-to-r"',
  ])("flags %s", (source) => {
    expect(findHardcodedColours(source).length).toBeGreaterThan(0);
  });

  it.each([
    'href="#section"',
    "hsl(var(--color-accent))",
    '"bg-surface"',
    '"issue #123"',
  ])("does not flag %s", (source) => {
    expect(findHardcodedColours(source)).toEqual([]);
  });

  it.each(["color:#fff", 'x = "#ffffff80"', 'className="text-[#fff]"'])(
    "flags edge case %s",
    (source) => {
      expect(findHardcodedColours(source).length).toBeGreaterThan(0);
    },
  );

  it.each(["hsl( var(--x))", "rgba(var(--x) / 0.5)"])("does not flag %s", (source) => {
    expect(findHardcodedColours(source)).toEqual([]);
  });

  it("reports line 3 for a hit inside a multi-line template string", () => {
    const hits = findHardcodedColours(["const s = `", "line", "  color:#fff;", "`;"].join(String.fromCharCode(10)));
    expect(hits.map((hit) => hit.line)).toEqual([3]);
  });

  it("reports the line number and the match", () => {
    const hits = findHardcodedColours('const a = 1;\nconst c = "#abcdef";');
    expect(hits).toEqual([{ line: 2, match: '#abcdef' }]);
  });
});

// Every source file, except tests and this folder's helpers, as raw text.
const sources = import.meta.glob(["/src/**/*.{ts,tsx}", "!/src/**/*.test.*", "!/src/test/**"], {
  query: "?raw",
  import: "default",
  eager: true,
}) as Record<string, string>;

describe("source tree", () => {
  it("reads the source files", () => {
    expect(Object.keys(sources).length).toBeGreaterThan(20);
  });

  it("has no hard-coded colours; all colours come from tokens", () => {
    const hits = Object.entries(sources).flatMap(([file, source]) =>
      findHardcodedColours(source).map(
        ({ line, match }) => `${file.replace(/^\//, "")}:${line} ${match}`,
      ),
    );
    expect(hits, `Hard-coded colours:\n${hits.join("\n")}`).toEqual([]);
  });
});
