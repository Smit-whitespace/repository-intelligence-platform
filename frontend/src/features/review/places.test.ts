import { describe, expect, it } from "vitest";
import type { ReviewExcerpt, ReviewOpinion } from "@/types/api";
import { excerptPlace, placesOf, rangeText } from "./places";

function excerpt(label: string, over: Partial<ReviewExcerpt>): ReviewExcerpt {
  return {
    label,
    path: "a.py",
    start_line: 1,
    end_line: 2,
    removed_start: null,
    removed_end: null,
    text: "",
    ...over,
  };
}

function opinion(excerpts: ReviewExcerpt[], changed: string[] = []): ReviewOpinion {
  return {
    model: "m",
    runs_on: "here",
    changes: [],
    problems: [],
    excerpts: Object.fromEntries(excerpts.map((item) => [item.label, item])),
    files: [],
    left_out: [],
    seconds: 1,
    changed_in_working_copy: changed,
  };
}

const removedOnly = { start_line: null, end_line: null, removed_start: 5, removed_end: 6 };

describe("placesOf", () => {
  it("merges touching and overlapping excerpts of one file, whatever their order", () => {
    const all = opinion([
      excerpt("E1", { start_line: 7, end_line: 9 }),
      excerpt("E2", { start_line: 1, end_line: 3 }),
      excerpt("E3", { start_line: 4, end_line: 6 }),
      excerpt("E4", { start_line: 5, end_line: 5 }),
    ]);

    expect(placesOf(["E1", "E2", "E3", "E4"], all)).toEqual([
      { path: "a.py", start: 1, end: 9, removed: false, changed: false },
    ]);
  });

  it("keeps a gap of a line, another file and the removed lines apart", () => {
    const all = opinion([
      excerpt("E1", { start_line: 1, end_line: 2 }),
      excerpt("E2", { start_line: 4, end_line: 5 }),
      excerpt("E3", { path: "b.py", start_line: 1, end_line: 2 }),
      excerpt("E4", removedOnly),
    ]);

    expect(placesOf(["E1", "E2", "E3", "E4"], all).map(rangeText)).toEqual([
      "a.py:1-2",
      "a.py:4-5",
      "b.py:1-2",
      "a.py:5-6",
    ]);
    expect(placesOf(["E4"], all)[0]?.removed).toBe(true);
  });

  it("marks a merged place changed if any part of it is", () => {
    const all = opinion(
      [excerpt("E1", { start_line: 1, end_line: 2 }), excerpt("E2", { start_line: 3, end_line: 4 })],
      ["E2"],
    );

    expect(placesOf(["E1", "E2"], all)).toEqual([
      { path: "a.py", start: 1, end: 4, removed: false, changed: true },
    ]);
    expect(placesOf(["E1"], all)[0]?.changed).toBe(false);
  });

  it("never merges hidden paths, and lists them last", () => {
    const all = opinion([
      excerpt("E1", { path: null, start_line: 1, end_line: 2 }),
      excerpt("E2", { path: null, start_line: 3, end_line: 4 }),
      excerpt("E3", { start_line: 9, end_line: 9 }),
    ]);

    expect(placesOf(["E1", "E2", "E3"], all).map((place) => place.path)).toEqual(["a.py", null, null]);
  });

  it("skips labels without an excerpt or without lines", () => {
    const all = opinion([excerpt("E1", { start_line: null, end_line: null })]);

    expect(placesOf(["E1", "E9"], all)).toEqual([]);
  });
});

describe("rangeText and excerptPlace", () => {
  it("writes one line without a range", () => {
    expect(rangeText({ path: "a.py", start: 4, end: 4 })).toBe("a.py:4");
    expect(rangeText({ path: "a.py", start: 4, end: 6 })).toBe("a.py:4-6");
  });

  it("names removed lines and hidden paths", () => {
    expect(excerptPlace(excerpt("E1", removedOnly))).toBe("a.py:5-6 (removed)");
    expect(excerptPlace(excerpt("E1", { path: null }))).toBe("path hidden");
  });
});
