// @vitest-environment node
import postcss from "postcss";
import tailwindcss from "tailwindcss";
import { describe, expect, it } from "vitest";
import config from "../../tailwind.config";

/** The CSS Tailwind writes for `css`, with `classes` as the only content. */
async function compile(css: string, classes: string[]): Promise<string> {
  const result = await postcss([
    tailwindcss({ ...config, content: [{ raw: classes.join(" ") }] }),
  ]).process(css, { from: undefined });
  return result.css;
}

describe("Tailwind colours", () => {
  it("has a class for each colour token and the CSS keywords, and none from Tailwind's palette", async () => {
    const css = await compile("@tailwind utilities;", [
      "text-foreground",
      "bg-surface/50",
      "bg-transparent",
      "text-current",
      "text-inherit",
      "text-white",
      "bg-black/40",
      "bg-gray-800",
      "border-red-500",
      "ring-blue-500",
    ]);

    for (const selector of [
      ".text-foreground",
      ".bg-surface\\/50",
      ".bg-transparent",
      ".text-current",
      ".text-inherit",
    ]) {
      expect(css).toContain(selector);
    }
    expect(css).not.toMatch(/white|black|gray|red-500|blue-500/);
  });

  it("draws a border without a colour class in the border token", async () => {
    const css = await compile("@tailwind base;", []);

    expect(css).toContain("border-color: hsl(var(--color-border)");
  });
});
