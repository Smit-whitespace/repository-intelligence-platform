import { describe, expect, it } from "vitest";
import type { AnswerCitations, Claim } from "@/types/api";
import { MARK_CLOSE, MARK_OPEN, groupLabels, labelsIn, markUnverified, withPaths } from "./citations";

function claim(text: string, status: Claim["status"] = "cited"): Claim {
  return {
    text,
    status,
    reason: status === "cited" ? null : "missing",
    labels: [],
  };
}

function answer(claims: Claim[], excerpts: AnswerCitations["excerpts"] = {}): AnswerCitations {
  return { claims, excerpts, shown: [] };
}

describe("labelsIn", () => {
  it.each([
    ["a [E3].", ["E3"]],
    ["a [E3][E5]", ["E3", "E5"]],
    ["a [E3, E5] b [E3]", ["E3", "E5"]],
    ["a [E3-E5]", ["E3", "E4", "E5"]],
    ["a [E3–E5]", ["E3", "E4", "E5"]],
    ["a [E5-E3]", ["E5", "E3"]],
    ["a `[E07]`", ["E7"]],
    ["E7 (E7) [e7] [E] [E1234]", []],
    ["`service.py [E1]` runs it", []],
    ["`rows[E1]` and `[E1] x`", []],
    ["`rows[E1]` then [E2]", ["E2"]],
    ["a `[E1][E2]`", ["E1", "E2"]],
    ["a `[E1], [E2]`", ["E1", "E2"]],
    ["a ` [E1] [E2] `", ["E1", "E2"]],
  ])("reads %j", (text, labels) => {
    expect(labelsIn(text)).toEqual(labels);
  });

  it("stops counting a broad group early", () => {
    expect(groupLabels("[E1-E999]")).toBeNull();
    expect(groupLabels("[E1-E3]")).toEqual(["E1", "E2", "E3"]);
    expect(groupLabels("[E1-E4]")).toBeNull();
  });
});

describe("withPaths", () => {
  const excerpts = {
    E1: { path: "a.py", start_line: 1, end_line: 3, status: "valid" as const },
    E2: { path: "b.py", start_line: 7, end_line: 7, status: "stale" as const },
  };

  it("writes a known label as its path and lines", () => {
    expect(withPaths("`A` runs [E1].", answer([], excerpts))).toBe("`A` runs (a.py:1-3).");
  });

  it("writes one line as a single number, drops backticks, keeps unknown labels", () => {
    expect(withPaths("`[E2]` and [E1, E9].", answer([], excerpts))).toBe(
      "(b.py:7) and (a.py:1-3)[E9].",
    );
  });

  it("leaves a label inside longer code alone", () => {
    const text = "Use `rows[E1]` and `service.py [E1]` here.";

    expect(withPaths(text, answer([], excerpts))).toBe(text);
  });

  it("writes a code span of several labels as several references", () => {
    expect(withPaths("See `[E1][E2]` and `[E1], [E2]`.", answer([], excerpts))).toBe(
      "See (a.py:1-3)(b.py:7) and (a.py:1-3), (b.py:7).",
    );
  });

  it("leaves fenced code and groups of more than three labels as written", () => {
    const text = "```\n[E1]\n```\n[E1-E999] [E1]";

    expect(withPaths(text, answer([], excerpts))).toBe("```\n[E1]\n```\n[E1-E999] (a.py:1-3)");
  });
});

describe("markUnverified", () => {
  it("marks the second of two identical sentences when only that one is unverified", () => {
    const text = "`A` runs. `A` runs.";
    const marked = markUnverified(text, answer([claim("`A` runs."), claim("`A` runs.", "unverified")]));

    expect(marked).toBe(`\`A\` runs. \`A\` runs.${MARK_OPEN}1${MARK_CLOSE}`);
  });

  it("works after an emoji", () => {
    const marked = markUnverified("Hi 😀 `A` runs.", answer([claim("`A` runs.", "unverified")]));

    expect(marked).toBe(`Hi 😀 \`A\` runs.${MARK_OPEN}0${MARK_CLOSE}`);
  });

  it("finds claims in text streamed with CRLF line breaks", () => {
    const marked = markUnverified(
      "First `A` runs.\r\nThen `B` stops.",
      answer([claim("`A` runs."), claim("`B` stops.", "unverified")]),
    );

    expect(marked).toBe(`First \`A\` runs.\nThen \`B\` stops.${MARK_OPEN}1${MARK_CLOSE}`);
  });

  it("leaves the answer unmarked where a claim is not found, and does not throw", () => {
    const text = "Something else.";

    expect(markUnverified(text, answer([claim("`A` runs.", "unverified")]))).toBe(text);
  });

  it("skips a match inside fenced code", () => {
    const text = "```\n`A` runs.\n```\n`A` runs.";
    const marked = markUnverified(text, answer([claim("`A` runs.", "unverified")]));

    expect(marked).toBe(`\`\`\`\n\`A\` runs.\n\`\`\`\n\`A\` runs.${MARK_OPEN}0${MARK_CLOSE}`);
  });

  it("does not mark a heading that looks like the claim", () => {
    const text = "### `Foo`\n- `Foo`";
    const marked = markUnverified(text, answer([claim("`Foo`", "unverified")]));

    expect(marked).toBe(`### \`Foo\`\n- \`Foo\`${MARK_OPEN}0${MARK_CLOSE}`);
  });

  it("marks a claim that contains a mark character", () => {
    const text = "`A`\uE000 runs.";
    const marked = markUnverified(text, answer([claim(text, "unverified")]));

    expect(marked).toBe(`\`A\` runs.${MARK_OPEN}0${MARK_CLOSE}`);
  });

  it("strips mark characters the model wrote", () => {
    const text = `Fake ${MARK_OPEN}0${MARK_CLOSE} mark.`;

    expect(markUnverified(text, answer([]))).toBe("Fake 0 mark.");
  });

  it("stays fast on a long answer", () => {
    const text = `${"`A` runs. ".repeat(20000)}`;
    const claims = Array.from({ length: 2000 }, () => claim("`A` runs.", "unverified"));
    const started = performance.now();

    markUnverified(text, answer(claims));

    expect(performance.now() - started).toBeLessThan(2000);
  });
});
