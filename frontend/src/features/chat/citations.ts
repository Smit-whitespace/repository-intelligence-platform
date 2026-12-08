import type { AnswerCitations } from "@/types/api";

/**
 * Label groups in an answer: `[E3]`, `[E3, E5]`, `[E3-E5]`. Same pattern as
 * `LABELS` in backend/app/citations/claims.py, so both sides read an answer alike.
 * Not global: share it freely; build a global copy to scan with.
 */
export const LABELS = /\[E\d{1,3}(?:\s*[,–-]\s*E\d{1,3})*\]/;

/** Labels with separators and nothing else: what a code span must hold to still be a citation. */
const LABEL_RUN = `${LABELS.source}(?:[\\s,]*${LABELS.source})*`;
/** A code span of only labels, such as `[E1]` or `[E1], [E2]`, in backticks. */
export const LABEL_ONLY_CODE = new RegExp(`^\`\\s*${LABEL_RUN}\\s*\`$`);
/**
 * Where a label counts, scanning left to right (`_TOKEN` in backend/app/citations/claims.py):
 * a code span of only labels (a label the model wrapped in backticks is still a label), any
 * other code span (a label inside it is code, not a citation), or a bare label.
 */
const TOKEN_SOURCE = `(\`\\s*${LABEL_RUN}\\s*\`)|(\`[^\`\\n]+\`)|(${LABELS.source})`;
/** Fenced code, as MarkdownMessage and the backend see it. */
const FENCE = /```(\w+)?\n([\s\S]*?)```/g;
/** A heading line; the backend never reads one as a claim. */
const HEADING_LINE = /^[ \t]*#{1,6}[ \t].*$/gm;

/** The most labels one claim may cite; `MAX_LABELS_PER_CLAIM` in backend/app/citations/checker.py. */
export const MAX_LABELS_PER_CLAIM = 3;

/**
 * Marks put after an unverified claim: `<MARK_OPEN>index<MARK_CLOSE>`. They are
 * private-use characters, which no model has a reason to write, and they are
 * stripped from the content first so none can be faked.
 */
export const MARK_OPEN = "\uE000";
export const MARK_CLOSE = "\uE001";
const MARK_CHARS = /[\uE000\uE001]/g;

/**
 * Distinct labels in order of appearance, ranges expanded. With `limit`, stops
 * once more than `limit` are found, so `[E1-E999]` costs no more than a short group.
 */
function collectLabels(text: string, limit = Infinity): string[] {
  const found = new Set<number>();
  const add = (number: number) => {
    found.add(number);
    return found.size > limit;
  };

  for (const group of text.matchAll(new RegExp(LABELS.source, "g"))) {
    for (const part of group[0].slice(1, -1).split(",")) {
      const numbers = [...part.matchAll(/E(\d{1,3})/g)].map((match) => Number(match[1]));

      if (numbers.length === 1 && add(numbers[0])) {
        return [...found].map((number) => `E${number}`);
      }

      for (let i = 0; i + 1 < numbers.length; i += 1) {
        const [start, end] = [numbers[i], numbers[i + 1]];
        // A backwards range such as E5-E3 is a typo: only its two ends count.
        const run = start <= end ? end - start + 1 : 0;

        if (run === 0) {
          add(start);
          add(end);
        }

        for (let k = 0; k < run; k += 1) {
          if (add(start + k)) {
            return [...found].map((number) => `E${number}`);
          }
        }
      }
    }
  }

  return [...found].map((number) => `E${number}`);
}

/**
 * Distinct labels in order of appearance, with ranges expanded. A label inside a code
 * span that holds more than labels is code and is not read.
 */
export function labelsIn(text: string): string[] {
  const counted = [...text.matchAll(new RegExp(TOKEN_SOURCE, "g"))]
    .filter((token) => token[2] === undefined)
    .map((token) => token[0]);

  return collectLabels(counted.join(" "));
}

/**
 * The labels of one group, or null when the group cites more than
 * `MAX_LABELS_PER_CLAIM`: the checker calls that too broad, so it is not expanded.
 */
export function groupLabels(group: string): string[] | null {
  const labels = collectLabels(group, MAX_LABELS_PER_CLAIM);
  return labels.length > MAX_LABELS_PER_CLAIM ? null : labels;
}

/** The content without the characters that stand for marks. */
export function stripMarks(content: string): string {
  return content.replace(MARK_CHARS, "");
}

/** Start and end of each fenced block and heading line: where no claim is looked for. */
function skippedRanges(text: string): Array<[number, number]> {
  return [...text.matchAll(FENCE), ...text.matchAll(HEADING_LINE)].map((match) => [
    match.index,
    match.index + match[0].length,
  ]);
}

/**
 * Put a mark after each unverified claim. Claims are looked up in order, each
 * searched for after the last one found, so a sentence written twice is marked
 * where it is the unverified one. A claim that is not found (or only inside
 * fenced code or a heading, which are never claims) is skipped and the answer
 * stays unmarked there.
 */
export function markUnverified(content: string, citations: AnswerCitations): string {
  // The backend splits the answer at "\n"; a streamed "\r\n" would shift nothing
  // but could keep a claim from matching.
  const text = stripMarks(content).replace(/\r\n?/g, "\n");
  const skipped = skippedRanges(text);
  const pieces: string[] = [];
  let taken = 0;
  let from = 0;

  citations.claims.forEach((claim, index) => {
    // The answer was stripped of mark characters, so the claim must be too.
    const needle = stripMarks(claim.text);

    if (!needle) {
      return;
    }

    let at = text.indexOf(needle, from);
    let range = skipped.find(([start, end]) => at >= start && at < end);

    while (at !== -1 && range) {
      at = text.indexOf(needle, range[1]);
      range = skipped.find(([start, end]) => at >= start && at < end);
    }

    if (at === -1) {
      return;
    }

    const end = at + needle.length;
    from = end;

    if (claim.status === "unverified") {
      pieces.push(text.slice(taken, end), `${MARK_OPEN}${index}${MARK_CLOSE}`);
      taken = end;
    }
  });

  pieces.push(text.slice(taken));

  return pieces.join("");
}

/**
 * Write each known label as `(path:start-end)`, leaving fenced code alone. The
 * rules for which labels to expand follow `with_paths` in backend/app/citations/checker.py,
 * which writes brackets for AI agents; people copying an answer get parentheses. Used when copying an
 * answer, so the copy names files instead of labels nobody can look up.
 */
export function withPaths(content: string, citations: AnswerCitations): string {
  const rewrite = (group: string) => {
    const labels = groupLabels(group);

    return labels === null ? null : labels.map((label) => reference(label, citations)).join("");
  };
  const outside = (piece: string) => replaceLabels(piece, rewrite);

  const pieces: string[] = [];
  let last = 0;

  for (const fence of content.matchAll(FENCE)) {
    pieces.push(outside(content.slice(last, fence.index)), fence[0]);
    last = fence.index + fence[0].length;
  }

  pieces.push(outside(content.slice(last)));

  return pieces.join("");
}

/**
 * Replace each label group that counts as a citation with `rewrite(group)`; null
 * leaves a group as written. A code span of only labels loses its backticks unless
 * one of its groups is left. A label inside any other code span is not touched
 * (`replace_labels` in backend/app/citations/claims.py).
 */
function replaceLabels(text: string, rewrite: (group: string) => string | null): string {
  return text.replace(new RegExp(TOKEN_SOURCE, "g"), (whole, only, code) => {
    if (code) {
      return whole;
    }

    let kept = false;
    const swap = (group: string) => {
      const next = rewrite(group);

      if (next === null) {
        kept = true;
        return group;
      }

      return next;
    };
    const labels = new RegExp(LABELS.source, "g");

    if (!only) {
      return whole.replace(labels, swap);
    }

    const rewritten = whole.slice(1, -1).trim().replace(labels, swap);

    return kept ? whole : rewritten;
  });
}

/** The lines of a range as written in a button or reference: `49` or `49-60`. */
export function lineRange(start: number, end: number): string {
  return start === end ? String(start) : `${start}-${end}`;
}

function reference(label: string, citations: AnswerCitations): string {
  const known = citations.excerpts[label];

  if (!known || known.path == null || known.start_line == null || known.end_line == null) {
    return `[${label}]`;
  }

  return `(${known.path}:${lineRange(known.start_line, known.end_line)})`;
}
