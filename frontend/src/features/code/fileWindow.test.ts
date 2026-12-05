import { describe, expect, it } from "vitest";
import type { FileContent } from "@/types/api";
import { initialWindow, joinLines, nextWindow, previousWindow } from "./fileWindow";

function chunk(start: number, end: number, total: number, content: string): FileContent {
  return {
    path: "src/a.py",
    start_line: start,
    end_line: end,
    total_lines: total,
    content,
    truncated: false,
    next_start_line: null,
  };
}

describe("initialWindow", () => {
  it("starts at the top when there is no target line", () => {
    expect(initialWindow(null)).toEqual({ start: 1, end: 2000 });
  });

  it("starts at the top for a line near it", () => {
    expect(initialWindow(10)).toEqual({ start: 1, end: 2000 });
  });

  it("puts a later line in the middle of the window", () => {
    expect(initialWindow(5000)).toEqual({ start: 4001, end: 6000 });
  });
});

describe("nextWindow", () => {
  it("is null when the loaded lines reach the end", () => {
    expect(nextWindow({ start: 1, end: 2000 }, 2000)).toBeNull();
  });

  it("follows the loaded lines", () => {
    expect(nextWindow({ start: 1, end: 2000 }, 4500)).toEqual({ start: 2001, end: 4000 });
  });
});

describe("previousWindow", () => {
  it("precedes the loaded lines", () => {
    expect(previousWindow({ start: 4001, end: 6000 })).toEqual({ start: 2001, end: 4000 });
  });

  it("stops at the first line", () => {
    expect(previousWindow({ start: 501, end: 2500 })).toEqual({ start: 1, end: 500 });
  });

  it("is null when the loaded lines start at the top", () => {
    expect(previousWindow({ start: 1, end: 2000 })).toBeNull();
  });
});

describe("joinLines", () => {
  const middle = joinLines(null, chunk(3, 4, 6, "c\nd\n"));

  it("takes the first window as it is", () => {
    expect(middle).toEqual({ start: 3, end: 4, total: 6, content: "c\nd\n" });
  });

  it("puts an earlier window in front", () => {
    expect(joinLines(middle, chunk(1, 2, 6, "a\nb\n"))).toEqual({
      start: 1,
      end: 4,
      total: 6,
      content: "a\nb\nc\nd\n",
    });
  });

  it("adds a later window at the end", () => {
    expect(joinLines(middle, chunk(5, 6, 6, "e\nf"))).toEqual({
      start: 3,
      end: 6,
      total: 6,
      content: "c\nd\ne\nf",
    });
  });

  it("keeps the same lines when the window is already joined", () => {
    expect(joinLines(middle, chunk(3, 4, 6, "c\nd\n"))).toBe(middle);
  });

  it("starts over from a window that does not touch the loaded lines", () => {
    expect(joinLines(middle, chunk(9, 9, 9, "i\n"))).toEqual({
      start: 9,
      end: 9,
      total: 9,
      content: "i\n",
    });
  });
});
