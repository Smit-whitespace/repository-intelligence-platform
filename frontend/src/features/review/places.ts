import type { ReviewExcerpt, ReviewOpinion } from "@/types/api";

export type Place = {
  path: string | null;
  start: number;
  end: number;
  removed: boolean;
  /** Some cited excerpt of this place differs from the working copy. */
  changed: boolean;
};

/** The staged lines of an excerpt, or the removed ones if it has only those; null if it has neither. */
export function spanOf(excerpt: ReviewExcerpt): Pick<Place, "start" | "end" | "removed"> | null {
  if (excerpt.start_line !== null && excerpt.end_line !== null) {
    return { start: excerpt.start_line, end: excerpt.end_line, removed: false };
  }

  if (excerpt.removed_start !== null && excerpt.removed_end !== null) {
    return { start: excerpt.removed_start, end: excerpt.removed_end, removed: true };
  }

  return null;
}

/**
 * The places a sentence cites: one per run of touching excerpts of the same
 * file and kind (added or removed lines), as `rip review --ask-model` prints
 * them. Excerpts whose path was hidden are never merged, as nothing says they
 * are the same file; they come last.
 */
export function placesOf(labels: string[], opinion: ReviewOpinion): Place[] {
  const changed = new Set(opinion.changed_in_working_copy);
  const runs = new Map<string, Place[]>();
  const hidden: Place[] = [];

  for (const label of labels) {
    const excerpt = opinion.excerpts[label];
    const span = excerpt && spanOf(excerpt);

    if (!excerpt || !span) {
      continue;
    }

    const place: Place = { path: excerpt.path, ...span, changed: changed.has(label) };

    if (excerpt.path === null) {
      hidden.push(place);
    } else {
      const key = `${place.removed ? "-" : "+"}${excerpt.path}`;
      runs.set(key, [...(runs.get(key) ?? []), place]);
    }
  }

  const places: Place[] = [];

  for (const spans of runs.values()) {
    const merged: Place[] = [];

    for (const span of [...spans].sort((a, b) => a.start - b.start)) {
      const last = merged[merged.length - 1];

      if (last && span.start <= last.end + 1) {
        last.end = Math.max(last.end, span.end);
        last.changed ||= span.changed;
      } else {
        merged.push({ ...span });
      }
    }

    places.push(...merged);
  }

  return [...places, ...hidden];
}

/** `path:10-14`, or `path:10` for one line. */
export function rangeText(place: Pick<Place, "path" | "start" | "end">): string {
  const lines = place.start === place.end ? `${place.start}` : `${place.start}-${place.end}`;

  return `${place.path}:${lines}`;
}

export function excerptPlace(excerpt: ReviewExcerpt): string {
  const span = spanOf(excerpt);

  if (excerpt.path === null || !span) {
    return "path hidden";
  }

  return `${rangeText({ ...span, path: excerpt.path })}${span.removed ? " (removed)" : ""}`;
}
