import { useState } from "react";
import { Button } from "@/components/ui/Button";
import { formatCount } from "@/lib/utils/format";
import { useUiStore } from "@/stores/uiStore";
import type { ImpactData, ImpactItem, ImpactPlace, ReviewImpact } from "@/types/api";
import { RangeButton } from "../chat/CitationMarks";

/** What the page shows before "Show all"; the rest is counted. */
const MAX_ITEMS = 5;
const MAX_PLACES = 8;
const NAMED = 3;

/**
 * The places a staged change may have broken. The sentences are those of
 * `rip review --staged --impact` (`backend/app/review/impact.py`): what was not
 * looked at is said, and an empty list never claims more than what was.
 */
export function Impact({ impact, root }: { impact: ReviewImpact; root: string }) {
  if ("error" in impact) {
    return (
      <section aria-labelledby="review-impact" className="max-w-[72ch] space-y-2">
        <Heading>Uses of the changed code</Heading>
        <p className="text-sm text-warning">{`${impact.error.charAt(0).toUpperCase()}${impact.error.slice(1)}.`}</p>
      </section>
    );
  }

  return <ImpactList impact={impact} root={root} />;
}

function Heading({ children }: { children: string }) {
  return (
    <h2 id="review-impact" className="text-sm font-semibold text-foreground">
      {children}
    </h2>
  );
}

function ImpactList({ impact, root }: { impact: ImpactData; root: string }) {
  const [showAll, setShowAll] = useState(false);
  const shown = showAll ? impact.items : impact.items.slice(0, MAX_ITEMS);
  const left = impact.items.slice(shown.length);
  const found = impact.items.length > 0;

  return (
    <section aria-labelledby="review-impact" className="max-w-[72ch] space-y-2">
      <Heading>{found ? "Check these" : "Uses of the changed code"}</Heading>
      <p className="text-sm">
        {found ? "Something changed and these places were not updated." : allClear(impact)}
      </p>
      {found ? <Items items={shown} root={root} showAll={showAll} label="Places to check" /> : null}
      {left.length ? (
        <p className="text-sm text-muted-foreground">
          {`${formatCount(left.length, "more changed definition")} with ${formatCount(placesOf(left), "place")}.`}
        </p>
      ) : null}
      {showAll && impact.others.length ? (
        <>
          <h3 className="text-sm font-medium text-foreground">Changed inside only</h3>
          <Items items={impact.others} root={root} showAll label="Changed inside only" />
        </>
      ) : null}
      {notes(impact, showAll).map((note) => (
        <p key={note} className="text-xs text-muted-foreground">
          {note}
        </p>
      ))}
      {hasMore(impact) ? (
        <Button
          variant="secondary"
          size="sm"
          aria-expanded={showAll}
          onClick={() => setShowAll((value) => !value)}
        >
          {showAll ? "Show less" : "Show all"}
        </Button>
      ) : null}
    </section>
  );
}

function Items({
  items,
  root,
  showAll,
  label,
}: {
  items: ImpactItem[];
  root: string;
  showAll: boolean;
  label: string;
}) {
  return (
    <ul aria-label={label} className="space-y-3">
      {items.map((item, index) => (
        <li key={index} className="text-sm">
          <Item item={item} root={root} showAll={showAll} />
        </li>
      ))}
    </ul>
  );
}

function Item({ item, root, showAll }: { item: ImpactItem; root: string; showAll: boolean }) {
  const places = showAll ? item.places : item.places.slice(0, MAX_PLACES);
  const more = item.places.length - places.length + item.more;
  // `Store(...): "path" is now called "folder"` reads better than without.
  const joint = item.what.startsWith('"') ? ": " : " ";
  const said = item.what === "changed inside" ? "" : `${joint}${item.what}`;

  return (
    <>
      <p>
        <span className="font-mono text-[0.9em]">{item.name}</span>
        <span>{`${said}${item.through ? ` (through ${item.through})` : ""}`}</span>{" "}
        <span className="font-mono text-xs text-muted-foreground">{item.path}</span>
      </p>
      {item.called_by ? (
        <p className="pl-4 text-xs text-muted-foreground">
          {`also called by the framework (${item.called_by})`}
        </p>
      ) : null}
      <ul className="mt-1 space-y-1 pl-4">
        {places.map((place, index) => (
          <li key={index}>
            <PlaceRow place={place} note={placeNote(item, place, index)} root={root} />
          </li>
        ))}
      </ul>
      {more ? (
        <p className="pl-4 text-xs text-muted-foreground">{`and ${formatCount(more, "more place")}`}</p>
      ) : null}
      {item.already_updated ? (
        <p className="pl-4 text-xs text-muted-foreground">
          {`Also changed in this commit: ${formatCount(item.already_updated, "place")}`}
        </p>
      ) : null}
    </>
  );
}

function PlaceRow({ place, note, root }: { place: ImpactPlace; note: string; root: string }) {
  const openFile = useUiStore((state) => state.openFile);

  return (
    <>
      {place.path_hidden ? (
        <span className="mx-0.5 font-mono text-xs text-muted-foreground">path hidden</span>
      ) : (
        <RangeButton
          range={{ path: place.path, start: place.line, end: place.line }}
          label={`${place.path}:${place.line}`}
          onOpen={() =>
            openFile({ rootDirectory: root, path: place.path, line: place.line, endLine: null })
          }
        />
      )}
      {note ? <span className="text-xs text-muted-foreground">{note}</span> : null}
    </>
  );
}

function placeNote(item: ImpactItem, place: ImpactPlace, index: number): string {
  // Of a related method, the first place is where it is defined.
  const isItself =
    item.through !== null && index === 0 && place.path === item.path && place.inside === item.name;

  return [
    isItself ? "the method itself, not changed" : "",
    place.is_import ? "imports it" : "",
    place.more_uses ? `${formatCount(place.more_uses, "more use")} in this file` : "",
    place.note ?? "",
  ]
    .filter(Boolean)
    .join("; ");
}

function placesOf(items: ImpactItem[]): number {
  return items.reduce((sum, item) => sum + item.places.length + item.more, 0);
}

/** What an empty list means, never more than what was looked at. */
function allClear(impact: ImpactData): string {
  if (impact.not_looked_for !== null) {
    return `Not looked for, because ${impact.not_looked_for}.`;
  }

  const isWhole =
    !impact.missing &&
    !impact.untracked &&
    !impact.not_read.length &&
    !impact.not_compared.length &&
    !impact.partly_read.length &&
    !impact.not_followed.length;

  return isWhole
    ? "Nothing removed is still used, and no call needs to change."
    : "In the files RIP looked at, nothing removed is still used, and no call needs to change.";
}

/** The places RIP is not sure of, each once. */
function unsurePlaces(impact: ImpactData): string[] {
  const places = impact.not_followed.map((item) => `${item.path}:${item.line}`);

  return [...new Set([...impact.partly_read, ...places])].sort();
}

function hasMore(impact: ImpactData): boolean {
  return (
    impact.items.length > MAX_ITEMS ||
    impact.items.some((item) => item.places.length > MAX_PLACES) ||
    impact.others.length > 0 ||
    impact.tests.length > 0 ||
    unsurePlaces(impact).length > 0 ||
    [impact.not_compared, impact.not_read, impact.changed_aliases].some((paths) => paths.length > NAMED)
  );
}

function some(paths: string[], showAll: boolean): string {
  const more = showAll ? 0 : paths.length - NAMED;

  return more > 0 ? `${paths.slice(0, NAMED).join(", ")} and ${more} more` : paths.join(", ");
}

/** The lines below the list, the closing sentence included. */
function notes(impact: ImpactData, showAll: boolean): string[] {
  const unsure = unsurePlaces(impact);
  const unsureFiles = new Set([...impact.partly_read, ...impact.not_followed.map((item) => item.path)]);
  const notLookedAt = notLookedAtParts(impact, showAll);

  return [
    impact.others.length ? changedInside(impact) : "",
    impact.tests.length
      ? `Test files that import the changed files: ${showAll ? impact.tests.join(", ") : impact.tests.length}`
      : "",
    impact.not_compared.length
      ? `Changed files RIP could not compare: ${some(impact.not_compared, showAll)}`
      : "",
    unsure.length
      ? `Read only in part, or with an import RIP could not follow: ${showAll ? unsure.join(", ") : formatCount(unsureFiles.size, "file")}`
      : "",
    notLookedAt.length ? `Not looked at: ${notLookedAt.join(", ")}.` : "",
    impact.changed_aliases.length
      ? `Not checked: whether a change to import aliases broke an import (${some(impact.changed_aliases, showAll)})`
      : "",
    // There is no list to be incomplete if there was nothing to look for.
    impact.not_looked_for !== null && !impact.not_compared.length ? "" : impact.may_be_incomplete,
  ].filter(Boolean);
}

function changedInside(impact: ImpactData): string {
  const count = impact.others.length;
  const noun = impact.items.length ? "other definition" : "definition";
  const places = impact.other_places;
  // Without a place nothing is said: RIP can't know that nobody uses it.
  const used = places
    ? `; ${formatCount(places, "place")} ${places === 1 ? "uses" : "use"} ${count === 1 ? "it" : "them"}`
    : "";

  return `${formatCount(count, noun)} changed inside only${used}.`;
}

function notLookedAtParts(impact: ImpactData, showAll: boolean): string[] {
  // Those among the changed files have a line of their own.
  const unread = impact.not_read.filter((path) => showAll || !impact.not_compared.includes(path));

  return [
    impact.untracked ? formatCount(impact.untracked, "untracked file") : "",
    unread.length
      ? `${formatCount(unread.length, "file")} RIP could not read (${some(unread, showAll)})`
      : "",
    impact.missing ? `${formatCount(impact.missing, "file")} for lack of time` : "",
  ].filter(Boolean);
}
