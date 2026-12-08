/**
 * The code panel's states as people see them: Chrome draws rendered.html in
 * each theme, and these checks read the drawn pixels. Token checks cannot see
 * a selection hidden under another highlight, or one that is drawn but
 * nearly the colour of the code.
 *
 * Each check takes the most common colour of a small area of a screenshot
 * (the background; letters are the minority), so it holds on any machine and
 * font and does not need reference images. Every measurement is printed as a
 * `MEASURED` line before it is asserted.
 */
import { expect, test, type Page, type TestInfo } from "@playwright/test";

const THEMES = ["workbench-dark", "workbench-light", "paper", "instrument"] as const;

/** The least contrast that a state needs to stand apart (WCAG non-text) and that text needs. */
const STAND_APART = 3;
const TEXT = 4.5;

/** The cited lines in rendered.html, from `states.tsx`. */
const CITED = { first: 10, last: 15 };
const PLAIN_LINE = 3;
const CITED_LINE = 12;

type Rgb = [number, number, number];
type Box = { x: number; y: number; width: number; height: number };
/** The part of Monaco's editor these checks use, inside the page. */
type PageEditor = {
  getDomNode(): HTMLElement | null;
  getModel(): { getLineMaxColumn(line: number): number } | null;
  getScrolledVisiblePosition(position: {
    lineNumber: number;
    column: number;
  }): { top: number; left: number; height: number } | null;
  setSelections(
    selections: Array<{
      selectionStartLineNumber: number;
      selectionStartColumn: number;
      positionLineNumber: number;
      positionColumn: number;
    }>,
  ): void;
  focus(): void;
  hasTextFocus(): boolean;
};

function luminance([red, green, blue]: Rgb): number {
  const [r, g, b] = [red, green, blue].map((value) => {
    const channel = value / 255;
    return channel <= 0.04045 ? channel / 12.92 : ((channel + 0.055) / 1.055) ** 2.4;
  });
  return 0.2126 * r + 0.7152 * g + 0.0722 * b;
}

function contrast(first: Rgb, second: Rgb): number {
  const [lighter, darker] = [luminance(first), luminance(second)].sort((a, b) => b - a);
  return (lighter + 0.05) / (darker + 0.05);
}

const hex = (colour: Rgb) => `rgb(${colour.join(",")})`;

/** Records a number in the report and the console, then returns it for asserting. */
function measured(info: TestInfo, what: string, ratio: number): number {
  const line = `${info.titlePath.slice(1, 2).join('')} | ${info.title} | ${what}: ${ratio.toFixed(2)}:1`;
  info.annotations.push({ type: "measured", description: line });
  console.log(`MEASURED ${line}`);
  return ratio;
}

/** How many pixels of each colour a region of the page has, read from a screenshot. */
async function colourCounts(page: Page, box: Box): Promise<Array<[Rgb, number]>> {
  const x = Math.floor(box.x);
  const y = Math.floor(box.y);
  const clip = {
    x,
    y,
    width: Math.max(1, Math.ceil(box.x + box.width) - x),
    height: Math.max(1, Math.ceil(box.y + box.height) - y),
  };
  const png = await page.screenshot({ clip });
  // The PNG is decoded by the page itself: drawn to a canvas and read back.
  return page.evaluate(async (base64): Promise<Array<[Rgb, number]>> => {
    const image = new Image();
    image.src = `data:image/png;base64,${base64}`;
    await image.decode();
    const canvas = document.createElement("canvas");
    canvas.width = image.width;
    canvas.height = image.height;
    const context = canvas.getContext("2d");
    if (!context) throw new Error("no 2d canvas");
    context.drawImage(image, 0, 0);
    const { data } = context.getImageData(0, 0, canvas.width, canvas.height);
    const counts = new Map<number, number>();
    for (let index = 0; index < data.length; index += 4) {
      const key = (data[index] << 16) | (data[index + 1] << 8) | data[index + 2];
      counts.set(key, (counts.get(key) ?? 0) + 1);
    }
    return [...counts].map(([key, count]) => [[(key >> 16) & 255, (key >> 8) & 255, key & 255], count]);
  }, png.toString("base64"));
}

/** The most common colour of a region: its background, as letters are the minority. */
async function modalColour(page: Page, box: Box): Promise<Rgb> {
  const counts = await colourCounts(page, box);
  return counts.reduce((best, entry) => (entry[1] > best[1] ? entry : best))[0];
}

const distance = (first: Rgb, second: Rgb) =>
  Math.hypot(...first.map((value, index) => value - second[index]));

/**
 * How many pixels of a region are mostly the letters' colour: nearer to it
 * than a third of the way to the background. Letters are anti-aliased, so
 * few pixels are exactly the text colour, and that differs by machine.
 */
async function letterPixels(page: Page, box: Box, letters: Rgb, background: Rgb): Promise<number> {
  const counts = await colourCounts(page, box);
  const reach = distance(letters, background) / 3;
  return counts
    .filter(([rgb]) => distance(rgb, letters) < reach)
    .reduce((sum, [, count]) => sum + count, 0);
}

/** A colour token of the current theme, as the browser resolves it. */
async function token(page: Page, name: string): Promise<Rgb> {
  return page.evaluate((tokenName): Rgb => {
    const probe = document.createElement("div");
    probe.style.color = `hsl(var(--color-${tokenName}))`;
    document.body.appendChild(probe);
    const resolved = getComputedStyle(probe).color;
    probe.remove();
    const [red, green, blue] = resolved.match(/[\d.]+/g)?.map(Number) ?? [];
    return [Math.round(red), Math.round(green), Math.round(blue)];
  }, name);
}

/** Within a few levels of a colour; a screenshot is not exact to the last bit. */
function isNear(actual: Rgb, expected: Rgb): boolean {
  return actual.every((value, index) => Math.abs(value - expected[index]) <= 3);
}

/** The text of one line of the editor (columns from, to; null is to its end), as a box on the page. */
async function textBox(page: Page, line: number, from: number, to: number | null): Promise<Box> {
  return page.evaluate(
    ([lineNumber, fromColumn, toColumn]): Box => {
      const editor = (
        window as unknown as { __rendered: { editor: { getEditors(): PageEditor[] } } }
      ).__rendered.editor.getEditors()[0];
      const node = editor.getDomNode();
      const model = editor.getModel();
      if (!node || !model) throw new Error("no editor");
      const end = toColumn ?? model.getLineMaxColumn(lineNumber);
      const start = editor.getScrolledVisiblePosition({
        lineNumber,
        column: fromColumn,
      });
      const finish = editor.getScrolledVisiblePosition({ lineNumber, column: end });
      if (!start || !finish) throw new Error(`line ${lineNumber} is not visible`);
      const rect = node.getBoundingClientRect();
      // Inside the line, away from the edges of the selection and the line.
      return {
        x: rect.left + start.left + 1,
        y: rect.top + start.top + 3,
        width: finish.left - start.left - 2,
        height: start.height - 6,
      };
    },
    [line, from, to] as const,
  );
}

type Place = {
  name: string;
  /** The selection: start line, start column, end line, end column. */
  selection: [number, number, number, number];
  /** The lines, with the columns of the text to measure, that the selection covers. */
  measure: Array<{ line: number; from: number; to: number | null }>;
};

/** Where code is selected: plain lines, cited lines, and one selection over both. */
const PLACES: Place[] = [
  {
    name: "plain code",
    selection: [PLAIN_LINE, 5, PLAIN_LINE, 40],
    measure: [{ line: PLAIN_LINE, from: 5, to: 40 }],
  },
  {
    name: "cited lines",
    selection: [CITED_LINE, 5, CITED_LINE, 40],
    measure: [{ line: CITED_LINE, from: 5, to: 40 }],
  },
  {
    name: "a selection over several lines, plain and cited",
    selection: [8, 5, 17, 20],
    measure: [
      { line: 8, from: 5, to: null },
      { line: CITED.first, from: 1, to: null },
      { line: CITED_LINE, from: 1, to: null },
      { line: CITED.last, from: 1, to: null },
      { line: 16, from: 1, to: null },
    ],
  },
];

/** Selects text in the editor and focuses it or not; returns the focus the editor really has. */
async function selectInEditor(
  page: Page,
  [startLine, startColumn, endLine, endColumn]: Place["selection"],
  focused: boolean,
): Promise<boolean> {
  const hasFocus = await page.evaluate(
    async ([a, b, c, d, wantFocus]): Promise<boolean> => {
      const editor = (
        window as unknown as { __rendered: { editor: { getEditors(): PageEditor[] } } }
      ).__rendered.editor.getEditors()[0];
      editor.setSelections([
        {
          selectionStartLineNumber: a as number,
          selectionStartColumn: b as number,
          positionLineNumber: c as number,
          positionColumn: d as number,
        },
      ]);
      if (wantFocus) {
        editor.focus();
      } else if (document.activeElement instanceof HTMLElement) {
        document.activeElement.blur();
      }
      // Two frames: Monaco draws a selection on the next one.
      await new Promise((resolve) => requestAnimationFrame(() => requestAnimationFrame(resolve)));
      return editor.hasTextFocus();
    },
    [startLine, startColumn, endLine, endColumn, focused] as const,
  );
  return hasFocus;
}

/** The colour of every run of selected code (what Monaco draws it in), as the browser computes it. */
async function selectedTextColours(page: Page): Promise<Rgb[]> {
  return page.evaluate((): Rgb[] =>
    [...document.querySelectorAll(".monaco-editor .view-line span.selected-code")].map((span) => {
      const [red, green, blue] = getComputedStyle(span).color.match(/[\d.]+/g)?.map(Number) ?? [];
      return [Math.round(red), Math.round(green), Math.round(blue)] as Rgb;
    }),
  );
}

async function clearSelections(page: Page) {
  await page.evaluate(async () => {
    const editor = (
      window as unknown as { __rendered: { editor: { getEditors(): PageEditor[] } } }
    ).__rendered.editor.getEditors()[0];
    editor.setSelections([
      {
        selectionStartLineNumber: 1,
        selectionStartColumn: 1,
        positionLineNumber: 1,
        positionColumn: 1,
      },
    ]);
    if (document.activeElement instanceof HTMLElement) document.activeElement.blur();
    window.getSelection()?.removeAllRanges();
    await new Promise((resolve) => requestAnimationFrame(() => requestAnimationFrame(resolve)));
  });
}

/** The text of a diff line, as a box, its computed colours, and a way to select it. */
async function diffLine(page: Page, sign: "+" | "-") {
  return page.evaluate((start) => {
    const line = [...document.querySelectorAll("#diff pre > div")].find((element) =>
      element.textContent?.startsWith(start),
    );
    const text = line?.firstChild;
    if (!line || !text) throw new Error(`no diff line starting with ${start}`);
    const range = document.createRange();
    range.selectNodeContents(text);
    const rect = range.getBoundingClientRect();
    const parse = (value: string): Rgb => {
      const [red, green, blue] = value.match(/[\d.]+/g)?.map(Number) ?? [];
      return [Math.round(red), Math.round(green), Math.round(blue)];
    };
    return {
      first: line.textContent?.[0] ?? "",
      box: {
        x: rect.left + 1,
        y: rect.top + 2,
        width: rect.width - 2,
        height: rect.height - 4,
      } as Box,
      text: parse(getComputedStyle(line).color),
      selectedText: parse(getComputedStyle(line, "::selection").color),
    };
  }, sign);
}

async function selectDiffLine(page: Page, sign: "+" | "-") {
  await page.evaluate(async (start) => {
    const line = [...document.querySelectorAll("#diff pre > div")].find((element) =>
      element.textContent?.startsWith(start),
    );
    const text = line?.firstChild;
    if (!text) throw new Error(`no diff line starting with ${start}`);
    const range = document.createRange();
    range.selectNodeContents(text);
    const selection = window.getSelection();
    selection?.removeAllRanges();
    selection?.addRange(range);
    await new Promise((resolve) => requestAnimationFrame(() => requestAnimationFrame(resolve)));
  }, sign);
}

for (const theme of THEMES) {
  test.describe(theme, () => {
    test.beforeEach(async ({ page }) => {
      await page.goto(`/rendered.html?theme=${theme}`);
      // Monaco has drawn the lines and the cited lines' bars.
      await page.waitForSelector(".monaco-editor .view-line");
      await page.waitForSelector(".monaco-editor .margin-view-overlays .cldr");
      await page.evaluate(() => document.fonts.ready);
      await page.mouse.move(890, 790);
    });

    for (const focused of [true, false]) {
      const state = focused ? "focused" : "unfocused";

      for (const place of PLACES) {
        test(`a selection on ${place.name} stands apart and keeps readable text (${state} editor)`, async ({
          page,
        }, info) => {
          const accent = await token(page, "accent");
          const onAccent = await token(page, "accent-foreground");

          await clearSelections(page);
          const before = await Promise.all(
            place.measure.map(async (part) =>
              modalColour(page, await textBox(page, part.line, part.from, part.to)),
            ),
          );

          const hasFocus = await selectInEditor(page, place.selection, focused);
          expect.soft(hasFocus, "the editor has the focus the check asked for").toBe(focused);

          const textColours = await selectedTextColours(page);
          expect.soft(textColours.length, "selected text is marked").toBeGreaterThan(0);

          const drawnColours = new Map<string, Rgb>();
          for (const [index, part] of place.measure.entries()) {
            const drawn = await modalColour(page, await textBox(page, part.line, part.from, part.to));
            const where = `line ${part.line}`;

            const apart = measured(info, `${where}: selection against the line unselected`, contrast(drawn, before[index]));
            expect.soft(apart, `${where}: selection against the line without it`).toBeGreaterThanOrEqual(STAND_APART);
            expect.soft(isNear(drawn, accent), `${where}: the drawn selection is the accent (${hex(drawn)} vs ${hex(accent)})`).toBe(true);

            drawnColours.set(hex(drawn), drawn);

            // The letters are drawn above the selection, not under it.
            const letters = await letterPixels(page, await textBox(page, part.line, part.from, part.to), onAccent, drawn);
            expect.soft(letters, `${where}: letters in the accent's text colour are drawn on the selection`).toBeGreaterThan(0);
          }

          // Each colour of selected text, on each colour the selection was drawn in.
          const distinct = new Map(textColours.map((colour) => [hex(colour), colour]));
          for (const [textName, colour] of distinct) {
            for (const [drawnName, drawn] of drawnColours) {
              const ratio = measured(info, `selected text ${textName} on the selection ${drawnName}`, contrast(colour, drawn));
              expect.soft(ratio, `selected text ${textName} on the selection ${drawnName}`).toBeGreaterThanOrEqual(TEXT);
            }
            expect.soft(isNear(colour, onAccent), `selected text is the accent's text colour (${textName} vs ${hex(onAccent)})`).toBe(true);
          }
        });
      }
    }

    for (const [sign, name] of [
      ["+", "an added line"],
      ["-", "a removed line"],
    ] as const) {
      test(`a selection on ${name} stands apart and keeps readable text`, async ({ page }, info) => {
        const accent = await token(page, "accent");
        const onAccent = await token(page, "accent-foreground");

        await clearSelections(page);
        const line = await diffLine(page, sign);
        const before = await modalColour(page, line.box);

        await selectDiffLine(page, sign);
        const drawn = await modalColour(page, line.box);
        const selected = await diffLine(page, sign);
        const letters = await letterPixels(page, line.box, onAccent, drawn);
        expect.soft(letters, `${name}: letters in the accent's text colour are drawn on the selection`).toBeGreaterThan(0);

        const apart = measured(info, `${name}: selection against the line unselected`, contrast(drawn, before));
        expect.soft(apart, `${name}: selection against the line without it`).toBeGreaterThanOrEqual(STAND_APART);
        expect.soft(isNear(drawn, accent), `the drawn selection is the accent (${hex(drawn)} vs ${hex(accent)})`).toBe(true);

        const ratio = measured(info, `${name}: selected text ${hex(selected.selectedText)} on the selection`, contrast(selected.selectedText, drawn));
        expect.soft(ratio, `${name}: selected text on the selection`).toBeGreaterThanOrEqual(TEXT);
        expect.soft(isNear(selected.selectedText, onAccent), `selected text is the accent's text colour (${hex(selected.selectedText)} vs ${hex(onAccent)})`).toBe(true);
      });

      test(`${name} starts with ${sign} and reads at 4.5:1`, async ({ page }, info) => {
        await clearSelections(page);
        const line = await diffLine(page, sign);
        const background = await modalColour(page, line.box);

        expect(line.first).toBe(sign);
        const ratio = measured(info, `${name}: text on its tint`, contrast(line.text, background));
        expect(ratio).toBeGreaterThanOrEqual(TEXT);
      });
    }

    test("the cited lines have a bar beside the first and last line, and none after them", async ({
      page,
    }, info) => {
      const accent = await token(page, "accent");
      await clearSelections(page);

      /** Whether a line has a bar, and the 2px of it beside the line number (where it would be). */
      const barAt = async (line: number) =>
        page.evaluate((lineNumber) => {
          const editor = (
            window as unknown as { __rendered: { editor: { getEditors(): PageEditor[] } } }
          ).__rendered.editor.getEditors()[0];
          const node = editor.getDomNode();
          const position = editor.getScrolledVisiblePosition({ lineNumber, column: 1 });
          if (!node || !position) throw new Error(`line ${lineNumber} is not visible`);
          const middle = node.getBoundingClientRect().top + position.top + position.height / 2;
          const marks = [...node.querySelectorAll(".margin-view-overlays .cldr")].filter((mark) => {
            const rect = mark.getBoundingClientRect();
            return rect.top <= middle && middle <= rect.bottom;
          });
          return { present: marks.length > 0, middle };
        }, line);

      // Where the bars are: the left edge of the first one.
      const edge = await page.evaluate(
        () =>
          document.querySelector(".monaco-editor .margin-view-overlays .cldr")?.getBoundingClientRect()
            .left ?? -1,
      );
      expect(edge, "the cited lines have a bar element").toBeGreaterThan(0);
      const spot = async (line: number): Promise<Box> => ({
        x: edge,
        y: (await barAt(line)).middle - 3,
        width: 2,
        height: 6,
      });

      const gutter = await modalColour(page, await spot(CITED.last + 1));
      expect((await barAt(CITED.last + 1)).present, "line 16 has no bar element").toBe(false);
      expect(isNear(gutter, accent), `line 16 shows no bar (${hex(gutter)})`).toBe(false);

      for (const line of [CITED.first, CITED_LINE, CITED.last]) {
        expect((await barAt(line)).present, `line ${line} has a bar element`).toBe(true);
        const drawn = await modalColour(page, await spot(line));
        const ratio = measured(info, `line ${line}: bar against the gutter`, contrast(drawn, gutter));
        expect.soft(ratio, `line ${line}: bar against the gutter`).toBeGreaterThanOrEqual(STAND_APART);
        expect.soft(isNear(drawn, accent), `line ${line}: the bar is the accent (${hex(drawn)} vs ${hex(accent)})`).toBe(true);
      }
    });
  });
}
