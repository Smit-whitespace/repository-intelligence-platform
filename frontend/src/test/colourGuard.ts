export interface ColourHit {
  line: number;
  match: string;
}

// Colours come from tokens (CSS variables and the Tailwind classes built on
// them), never from literals in components. Each rule finds one kind of literal.
const RULES: RegExp[] = [
  // #rgb, #rgba, #rrggbb, #rrggbbaa right after a quote, backtick, [, ( or :.
  // A hex after a space is prose ("issue #123"); "#section" is not hex.
  /(?<=["'`[(:])#(?:[0-9a-fA-F]{3,4}|[0-9a-fA-F]{6}|[0-9a-fA-F]{8})(?![0-9a-zA-Z_-])/g,
  // Colour functions that do not take a token variable.
  /\b(?:rgba?|hsla?)\((?!\s*var\()/g,
  // Tailwind arbitrary colour classes.
  /\b(?:bg|text|border|ring|outline|fill|stroke|from|via|to|divide|shadow|decoration|caret|accent|placeholder)-\[(?:#|rgb|hsl)/g,
  // Gradients are a spec anti-goal.
  /\bbg-gradient-/g,
];

export function findHardcodedColours(source: string): ColourHit[] {
  const hits: ColourHit[] = [];
  source.split("\n").forEach((text, index) => {
    for (const rule of RULES) {
      for (const found of text.matchAll(rule)) {
        hits.push({ line: index + 1, match: found[0] });
      }
    }
  });
  return hits;
}
