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
  setPosition(position: { lineNumber: number; column: number }): void;
  focus(): void;
  hasTextFocus(): boolean;
  getAction(id: string): unknown;
  getContribution(id: string): unknown;
  updateOptions(options: { cursorBlinking: "solid" }): void;
  getScrollTop(): number;
  setScrollTop(top: number): void;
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

/** How many pixels of a region are within a few levels of a colour. */
async function pixelsNear(page: Page, box: Box, colour: Rgb): Promise<number> {
  const counts = await colourCounts(page, box);
  return counts.filter(([rgb]) => isNear(rgb, colour)).reduce((sum, [, count]) => sum + count, 0);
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

// The first load of a cold Vite (CI) pre-bundles Monaco and React and reloads
// the page; load it once, and again, before any check looks at it.
test.beforeAll(async ({ browser }) => {
  const page = await browser.newPage();
  for (let load = 0; load < 2; load++) {
    await page.goto("/rendered.html", { waitUntil: "networkidle" });
    await page.waitForSelector(".monaco-editor .view-line");
  }
  await page.close();
});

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

    // The code panel loads Monaco's editor API, and Monaco's find, bracket
    // matching and selection highlights come with it (checked in Chrome:
    // Ctrl+F opens the find widget); word highlights are switched off in
    // MonacoView, as Monaco draws them in its own grey. Each of them is
    // drawn in the layer the selection is lifted above, so each is measured
    // against the selection. "value1" is on lines 1 and 10 to 19:
    // the caret is on line 10, so that is the current match, on a cited line.
    test("find: the current match stands apart from the other matches and from plain code", async ({
      page,
    }, info) => {
      const accent = await token(page, "accent");
      await page.evaluate(() => {
        const editor = (
          window as unknown as { __rendered: { editor: { getEditors(): PageEditor[] } } }
        ).__rendered.editor.getEditors()[0];
        editor.setPosition({ lineNumber: 10, column: 1 });
        editor.focus();
      });
      await page.keyboard.press("Control+f");
      await page.waitForSelector(".monaco-editor .find-widget.visible");
      await page.keyboard.press("Control+a");
      await page.keyboard.type("value1");
      await page.waitForSelector(".monaco-editor .currentFindMatch");
      await page.waitForTimeout(500);

      const match = (line: number) => textBox(page, line, 7, 14);
      const current = await modalColour(page, await match(10));
      const otherCited = await modalColour(page, await match(11));
      const otherPlain = await modalColour(page, await match(16));
      const plain = await modalColour(page, await match(6));

      expect(isNear(current, accent), `the current match is the accent (${hex(current)} vs ${hex(accent)})`).toBe(true);
      const results: Array<[string, Rgb]> = [
        ["the other matches on the cited lines", otherCited],
        ["the other matches on plain lines", otherPlain],
        ["plain code", plain],
      ];
      for (const [name, colour] of results) {
        const ratio = measured(info, `find: the current match against ${name}`, contrast(current, colour));
        expect.soft(ratio, `find: the current match against ${name}`).toBeGreaterThanOrEqual(STAND_APART);
      }
      measured(info, "find: the other matches (plain lines) against plain code", contrast(otherPlain, plain));
      expect.soft(isNear(otherPlain, plain), "the other matches are drawn, not plain").toBe(false);
    });

    test("selection highlights: the other occurrences of the selected text stand apart from the selection", async ({
      page,
    }, info) => {
      const accent = await token(page, "accent");
      await clearSelections(page);
      // "const" is at the start of every line; line 3 is selected, line 6 is another occurrence.
      const word = (line: number) => textBox(page, line, 1, 6);
      const plain = await modalColour(page, await word(6));
      await selectInEditor(page, [3, 1, 3, 6], true);
      await page.waitForSelector(".monaco-editor .selectionHighlight");
      const selected = await modalColour(page, await word(3));
      const other = await modalColour(page, await word(6));

      expect(isNear(selected, accent), `the selection is the accent (${hex(selected)} vs ${hex(accent)})`).toBe(true);
      const ratio = measured(info, `selection highlight: the selection ${hex(selected)} against another occurrence ${hex(other)} (plain ${hex(plain)})`, contrast(selected, other));
      expect.soft(ratio, "the selection against another occurrence").toBeGreaterThanOrEqual(STAND_APART);
      measured(info, "selection highlight: another occurrence against plain code", contrast(other, plain));
    });

    test("word highlights are off: a caret or selection in a word marks no other occurrence in grey", async ({
      page,
    }) => {
      await clearSelections(page);
      await selectInEditor(page, [3, 1, 3, 6], true);
      await page.waitForSelector(".monaco-editor .selectionHighlight");
      await page.waitForTimeout(500);
      const words = await page.evaluate(
        () => document.querySelectorAll(".monaco-editor [class*='wordHighlight']").length,
      );
      expect(words).toBe(0);
    });

    // Monaco matches a bracket only for a caret beside it; a selection over a
    // bracket draws no match, so the match never competes with the selection.
    test("bracket matching: drawn for a caret, not under a selection", async ({ page }) => {
      await clearSelections(page);
      // Line 3 is `const value3 = compute("line 3", 3);`; the `(` is at column 23.
      await page.evaluate(() => {
        const editor = (
          window as unknown as { __rendered: { editor: { getEditors(): PageEditor[] } } }
        ).__rendered.editor.getEditors()[0];
        editor.setPosition({ lineNumber: 3, column: 24 });
        editor.focus();
      });
      await page.waitForSelector(".monaco-editor .bracket-match");

      await selectInEditor(page, [3, 17, 3, 24], true);
      await page.waitForTimeout(500);
      const matches = await page.evaluate(
        () => document.querySelectorAll(".monaco-editor .bracket-match").length,
      );
      expect(matches).toBe(0);
    });

    test("the caret is visible, also on the cited lines", async ({ page }, info) => {
      const accent = await token(page, "accent");
      for (const line of [PLAIN_LINE, CITED_LINE]) {
        await clearSelections(page);
        await page.evaluate((lineNumber) => {
          const editor = (
            window as unknown as { __rendered: { editor: { getEditors(): PageEditor[] } } }
          ).__rendered.editor.getEditors()[0];
          editor.updateOptions({ cursorBlinking: "solid" });
          editor.setPosition({ lineNumber, column: 10 });
          editor.focus();
        }, line);
        // The editor takes the focus and draws the caret a few frames later; on a busy
        // machine the one of the line before is still there, so its line is checked too.
        const caretOnLine = () =>
          page.evaluate((lineNumber) => {
            const editor = (
              window as unknown as { __rendered: { editor: { getEditors(): PageEditor[] } } }
            ).__rendered.editor.getEditors()[0];
            const rect = document.querySelector(".monaco-editor .cursors-layer .cursor")?.getBoundingClientRect();
            const node = editor.getDomNode();
            const place = editor.getScrolledVisiblePosition({ lineNumber, column: 10 });
            if (!rect || !node || !place) return null;
            const top = node.getBoundingClientRect().top + place.top;
            if (Math.abs(rect.top - top) > 3) return null;
            return { x: rect.left, y: rect.top + 3, width: Math.max(1, rect.width), height: rect.height - 6 };
          }, line);
        await expect.poll(caretOnLine, { message: `line ${line} has a caret` }).not.toBeNull();
        const caret = (await caretOnLine()) as Box;
        let drawn = 0;
        await expect
          .poll(async () => (drawn = await pixelsNear(page, caret, accent)), {
            message: `line ${line}: the caret is drawn in the accent`,
          })
          .toBeGreaterThan(0);
        info.annotations.push({ type: "measured", description: `line ${line}: caret pixels in the accent ${drawn}` });
        console.log(`MEASURED ${theme} | caret on line ${line}: ${drawn} accent pixels`);
      }
    });

    test("scrolling keeps the selection on its lines", async ({ page }, info) => {
      const accent = await token(page, "accent");
      await selectInEditor(page, [8, 5, 17, 20], true);
      for (const top of [38, 95]) {
        await page.evaluate(async (scrollTop) => {
          const editor = (
            window as unknown as { __rendered: { editor: { getEditors(): PageEditor[] } } }
          ).__rendered.editor.getEditors()[0];
          editor.setScrollTop(scrollTop);
          await new Promise((resolve) => requestAnimationFrame(() => requestAnimationFrame(resolve)));
        }, top);
        for (const line of [10, CITED_LINE, 16]) {
          const drawn = await modalColour(page, await textBox(page, line, 1, null));
          info.annotations.push({ type: "measured", description: `scrolled ${top}px, line ${line}: ${hex(drawn)}` });
          expect(isNear(drawn, accent), `scrolled ${top}px, line ${line} is selected (${hex(drawn)} vs ${hex(accent)})`).toBe(true);
        }
      }
    });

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

/** The text of an element against the colour it is drawn on. */
async function textRatio(page: Page, info: TestInfo, what: string, text: string | RegExp, exact = false) {
  const element = page.getByText(text, { exact }).first();
  await element.scrollIntoViewIfNeeded();
  const box = await element.boundingBox();
  expect(box, `${what} is drawn`).not.toBeNull();
  const letters = await element.evaluate((node): Rgb => {
    const [red, green, blue] = getComputedStyle(node).color.match(/[\d.]+/g)?.map(Number) ?? [];
    return [Math.round(red), Math.round(green), Math.round(blue)];
  });
  const background = await modalColour(page, box as Box);
  const ratio = measured(info, `${what}: text on its background`, contrast(letters, background));
  expect.soft(ratio, `${what}: text on its background`).toBeGreaterThanOrEqual(TEXT);
}

/**
 * The Review page's parts (`?view=review` of the same page), drawn with the
 * real components: text must read on what it sits on, a marker must not rest
 * on colour alone, and a long path must not push the page sideways.
 */
for (const theme of THEMES) {
  test.describe(`review page, ${theme}`, () => {
    test.beforeEach(async ({ page }) => {
      await page.goto(`/rendered.html?theme=${theme}&view=review`);
      await page.waitForSelector("#review h2");
      await page.evaluate(() => document.fonts.ready);
      await page.mouse.move(890, 790);
    });

    test("a pattern finding reads: rule id, place and message", async ({ page }, info) => {
      await textRatio(page, info, "rule id", "debug-print", true);
      await textRatio(page, info, "finding message", "A print call is left in.");
      await textRatio(page, info, "finding place", "src/app.py:12", true);
    });

    test("an impact place reads, and is a button", async ({ page }, info) => {
      await textRatio(page, info, "changed definition", "count_tokens", true);
      await textRatio(page, info, "impact place", "src/service.py:19", true);
      await textRatio(page, info, "impact note", "imports it; 1 more use in this file", true);
      await textRatio(page, info, "incomplete list", /This list may be incomplete/);
      await textRatio(page, info, "no impact list", /^The impact list did not work/);
      await expect(page.getByRole("button", { name: "Open src/service.py, line 19" })).toBeVisible();
    });

    test("a cited line reads, and its place is a button", async ({ page }, info) => {
      await textRatio(page, info, "cited line", /Before: x was 1/);
      await textRatio(page, info, "cited place", "src/app.py:10-13", true);
      await expect(page.getByRole("button", { name: /Open src\/app\.py, lines 10 to 13/ }).first()).toBeVisible();
    });

    test("a line changed in the working copy says so in words, and reads", async ({ page }, info) => {
      const button = page.getByRole("button", { name: /no longer match the file/ });
      await expect(button).toContainText("changed");
      await textRatio(page, info, "changed mark", "changed", true);
    });

    test("an unverified line has a marker with words, and reads", async ({ page }, info) => {
      const mark = page.getByLabel(/^unverified: No citation/);
      await expect(mark).toContainText("unverified");
      await textRatio(page, info, "unverified marker", "unverified", true);
      await textRatio(page, info, "unverified line", "Something else changed.");
    });

    test("a possible problem reads", async ({ page }, info) => {
      // Hidden first, as on the real page: the count line and the button read.
      await textRatio(
        page,
        info,
        "problem count line",
        "The model raised 1 possible problem: 1 confirmed by its second look, 0 rejected, 0 not checked.",
        true,
      );
      const show = page.getByRole("button", { name: "Show 1 possible problem" });
      await expect(show).toBeVisible();
      await textRatio(page, info, "show problems button", "Show 1 possible problem", true);
      await show.click();

      await textRatio(page, info, "problem", "It breaks the lookup");
      await textRatio(page, info, "fails when", /Fails when/);
      await textRatio(page, info, "opinion sentence", /^Opinion of qwen3:8b/);
    });

    test("an open Show change marks added and removed lines with + and -, and reads", async ({ page }, info) => {
      await page.getByRole("button", { name: "Show change" }).first().click();
      const added = page.getByText("+new = 3", { exact: true });
      const removed = page.getByText("-old = 2", { exact: true });
      await expect(added).toBeVisible();
      await expect(removed).toBeVisible();
      await textRatio(page, info, "added line", "+new = 3", true);
      await textRatio(page, info, "removed line", "-old = 2", true);
      await textRatio(page, info, "unchanged line", "keep = 1", true);

      // The tints differ from each other and from plain code: more than the mark tells them apart.
      const colourOf = async (text: string) => {
        const box = (await page.getByText(text, { exact: true }).boundingBox()) as Box;
        return modalColour(page, box);
      };
      const [plain, add, remove] = [await colourOf("keep = 1"), await colourOf("+new = 3"), await colourOf("-old = 2")];
      expect(distance(add, plain), "the added line is tinted").toBeGreaterThan(3);
      expect(distance(remove, plain), "the removed line is tinted").toBeGreaterThan(3);
      expect(distance(add, remove), "added and removed tints differ").toBeGreaterThan(3);
    });

    test("a 120-character path does not make the page scroll sideways at 800 px", async ({ page }) => {
      await page.getByRole("button", { name: "Show change" }).nth(1).click();
      const measure = await page.evaluate(() => {
        const column = document.getElementById("review") as HTMLElement;
        const long = [...document.querySelectorAll("button")].find((node) =>
          node.textContent?.includes("directory_0/"),
        );
        return {
          width: column.clientWidth,
          scroll: column.scrollWidth,
          page: document.documentElement.scrollWidth,
          viewport: window.innerWidth,
          pathLength: long?.textContent?.replace(/:.*$/, "").replace("changed", "").length ?? 0,
        };
      });

      expect(measure.pathLength, "the long path is on the page").toBeGreaterThanOrEqual(120);
      expect(measure.width).toBe(800);
      expect(measure.scroll, "the column does not scroll sideways").toBeLessThanOrEqual(measure.width);
      expect(measure.page, "the page does not scroll sideways").toBeLessThanOrEqual(measure.viewport);
    });
  });
}

/**
 * The code panel's Graph tab (`?view=graph&state=`) at the panel's least
 * width: every state reads, and nothing pushes the panel sideways.
 */
const GRAPH_STATES: Record<string, string[]> = {
  lists: [
    "Used by 34 places (may be incomplete)",
    "api/routes/chat.py",
    "165",
    "Tests: 2 files (not counted above)",
    "Uses 3 project files",
    "citations/checker.py",
    "20",
    "CitationChecker",
    "only imports it",
    "only imported",
    "This list may be incomplete: RIP cannot follow every call.",
  ],
  incomplete: [
    "Reading the project: 120 files to go.",
    "RIP could not read all of this file, so uses may be missing from both lists.",
    "Used by at least 34 places (may be incomplete)",
    "There is more than is listed: at most 200 places each way, and 1,000 names.",
    "Not read or not followed: 2",
  ],
  "not-all-read": [
    "RIP did not read all files of this project, so uses in the other files are missing here.",
  ],
  outdated: [
    "RIP has not finished reading the files again. This may be from before your last edit.",
    "Look again",
  ],
  "no-use": ["No use found. That does not mean there is none."],
  framework: ["Called by the framework (@router.post)."],
  "not-covered": ["This language is not covered"],
  loading: ["Loading graph"],
  error: ["The project folder was not found.", "Try again"],
};

for (const theme of THEMES) {
  test.describe(`graph tab, ${theme}`, () => {
    const open = async (page: Page, state: string) => {
      await page.goto(`/rendered.html?theme=${theme}&view=graph&state=${state}`);
      await page.waitForSelector("#panel .monaco-editor .view-line");
      await page.evaluate(() => document.fonts.ready);
    };

    /** Scrolls the code if given a position, and tells where it is. */
    const scrollCode = (page: Page, top?: number) =>
      page.evaluate((to) => {
        const view = (
          window as unknown as { __rendered: { editor: { getEditors(): PageEditor[] } } }
        ).__rendered.editor.getEditors()[0];
        if (to !== undefined) view.setScrollTop(to);
        return view.getScrollTop();
      }, top);

    for (const [state, texts] of Object.entries(GRAPH_STATES)) {
      test(`${state}: reads, and fits in 360 px`, async ({ page }, info) => {
        await open(page, state);
        await page.getByRole("tab", { name: "Graph" }).click();
        await page.mouse.move(890, 790);
        for (const text of texts) await textRatio(page, info, text, text, true);

        for (const fold of await page.locator("#panel summary").all()) await fold.click();
        const widths = await page.evaluate(() => {
          const panel = document.getElementById("panel") as HTMLElement;
          const view = document.querySelector("#code-panel-view-graph > div") as HTMLElement;
          return [panel, view].map((node) => [node.clientWidth, node.scrollWidth]);
        });
        expect(widths[0][0]).toBe(360);
        for (const [width, scroll] of widths) expect(scroll).toBeLessThanOrEqual(width);
        // To look at; nothing compares it.
        await page.locator("#panel").screenshot({ path: info.outputPath(`${state}.png`) });
      });
    }

    test("nothing of the code shows through the graph", async ({ page }) => {
      await open(page, "no-use");
      await page.getByRole("tab", { name: "Graph" }).click();
      await expect(page.getByText("No use found. That does not mean there is none.")).toBeVisible();
      const view = (await page.locator("#code-panel-view-graph").boundingBox()) as Box;
      const surface = hex(await modalColour(page, view));

      // Scrolled, Monaco shows its scrollbar for a moment, also inside an invisible parent.
      await scrollCode(page, 1234);
      await expect(page.locator("#panel .scrollbar.vertical")).toHaveClass(/(^| )visible( |$)/);
      const edge = { ...view, x: view.x + view.width - 10, width: 8 };
      const colours = (await colourCounts(page, edge)).map(([colour]) => hex(colour));
      expect(colours).toEqual([surface]);
    });

    test("the code keeps its place behind the graph, and is out of reach there", async ({ page }) => {
      await open(page, "lists");
      const before = await scrollCode(page, 1234);
      expect(before).toBe(1234);

      await page.getByRole("tab", { name: "Code" }).focus();
      await page.keyboard.press("ArrowRight");
      await expect(page.getByRole("tab", { name: "Graph" })).toBeFocused();
      await expect(page.getByLabel("Show")).toBeVisible();
      await expect(page.locator("#panel .monaco-editor .view-line").first()).toBeHidden();
      await page.keyboard.press("Tab");
      await expect(page.getByLabel("Show")).toBeFocused();

      await page.getByRole("tab", { name: "Code" }).click();
      await expect(page.locator("#panel .monaco-editor .view-line").first()).toBeVisible();
      expect(await scrollCode(page)).toBe(before);
    });
  });
}
