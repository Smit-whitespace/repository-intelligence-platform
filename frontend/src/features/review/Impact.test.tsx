import { fireEvent, render, screen, within } from "@testing-library/react";
import { beforeEach, describe, expect, it } from "vitest";
import { useUiStore } from "@/stores/uiStore";
import type { ImpactData, ImpactItem, ImpactPlace } from "@/types/api";
import { Impact } from "./Impact";

const SENTENCE = "This list may be incomplete: RIP cannot follow every call.";

const EMPTY: ImpactData = {
  items: [],
  others: [],
  other_places: 0,
  tests: [],
  not_followed: [],
  partly_read: [],
  missing: 0,
  untracked: 0,
  not_read: [],
  not_compared: [],
  not_looked_for: null,
  changed_aliases: [],
  may_be_incomplete: SENTENCE,
};

function place(path: string, line: number, more: Partial<ImpactPlace> = {}): ImpactPlace {
  return { path, path_hidden: false, line, inside: "", note: null, is_import: false, more_uses: 0, ...more };
}

function item(name: string, places: ImpactPlace[], more: Partial<ImpactItem> = {}): ImpactItem {
  return {
    path: "src/tokens.py",
    name,
    what: "was removed",
    places,
    more: 0,
    already_updated: 0,
    through: null,
    called_by: null,
    ...more,
  };
}

function show(data: Partial<ImpactData>) {
  return render(<Impact impact={{ ...EMPTY, ...data }} root="A:/repo" />);
}

const many = (count: number) => Array.from({ length: count }, (_, index) => place(`src/m${index}.py`, index + 1));

beforeEach(() => {
  useUiStore.setState({ codePanel: null, codePanelMaximized: false, codePanelOpenCount: 0 });
});

describe("Impact with places to check", () => {
  it("names what changed and opens a place at its line", () => {
    show({
      items: [item("count_tokens", [place("src/a.py", 19, { is_import: true, more_uses: 1 })], { already_updated: 2 })],
    });

    expect(screen.getByRole("heading", { name: "Check these" })).toBeInTheDocument();
    expect(screen.getByText("count_tokens")).toBeInTheDocument();
    expect(screen.getByText(/was removed/)).toBeInTheDocument();
    expect(screen.getByText("imports it; 1 more use in this file")).toBeInTheDocument();
    expect(screen.getByText("Also changed in this commit: 2 places")).toBeInTheDocument();
    expect(screen.getByText(SENTENCE)).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Open src/a.py, line 19" }));
    expect(useUiStore.getState().codePanel).toMatchObject({
      rootDirectory: "A:/repo",
      path: "src/a.py",
      line: 19,
    });
  });

  it("says what RIP knows about a place and a definition", () => {
    show({
      items: [
        item("Store.search", [
          place("src/tokens.py", 3, { inside: "Store.search" }),
          place("src/b.py", 4, { note: "changed in your working copy, not staged" }),
        ], { what: 'now requires "limit"', through: "VectorStore", called_by: "@router.get" }),
      ],
    });

    expect(screen.getByText(/now requires "limit" \(through VectorStore\)/)).toBeInTheDocument();
    expect(screen.getByText("the method itself, not changed")).toBeInTheDocument();
    expect(screen.getByText("changed in your working copy, not staged")).toBeInTheDocument();
    expect(screen.getByText("also called by the framework (@router.get)")).toBeInTheDocument();
  });

  it("gives a place with a masked path no link", () => {
    show({ items: [item("f", [place("src/ghp_…(28 chars).py", 2, { path_hidden: true })])] });

    expect(screen.getByText("path hidden")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /^Open/ })).toBeNull();
  });

  it("shows at most 8 places of a definition and 5 definitions, counts the rest, and shows all on request", () => {
    show({
      items: [
        item("big", many(11), { more: 1 }),
        ...Array.from({ length: 6 }, (_, index) => item(`small${index}`, [place("src/z.py", index + 20)])),
      ],
    });

    expect(screen.getAllByRole("button", { name: /^Open/ })).toHaveLength(8 + 4);
    expect(screen.getByText("and 4 more places")).toBeInTheDocument();
    expect(screen.getByText("2 more changed definitions with 2 places.")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Show all" }));
    expect(screen.getAllByRole("button", { name: /^Open/ })).toHaveLength(11 + 6);
    // Of these the server gave no place, so they stay counted.
    expect(screen.getByText("and 1 more place")).toBeInTheDocument();
    expect(screen.queryByText(/more changed definitions/)).toBeNull();

    fireEvent.click(screen.getByRole("button", { name: "Show less" }));
    expect(screen.getAllByRole("button", { name: /^Open/ })).toHaveLength(12);
  });

  it("has no Show all button when everything is shown", () => {
    show({ items: [item("f", many(2))] });

    expect(screen.queryByRole("button", { name: "Show all" })).toBeNull();
  });
});

describe("Impact without a place to check", () => {
  it("says so quietly, counts what changed inside, and lists it on request", () => {
    show({
      others: [item("run", [place("src/c.py", 7)], { what: "changed inside" })],
      other_places: 1,
      tests: ["tests/test_c.py"],
    });

    expect(
      screen.getByText("Nothing removed is still used, and no call needs to change."),
    ).toBeInTheDocument();
    expect(screen.queryByText("Check these")).toBeNull();
    expect(screen.getByText("1 definition changed inside only; 1 place uses it.")).toBeInTheDocument();
    expect(screen.getByText("Test files that import the changed files: 1")).toBeInTheDocument();
    expect(screen.queryByText(/tests\/test_c\.py/)).toBeNull();
    expect(screen.getByText(SENTENCE)).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Show all" }));
    const inside = screen.getByRole("list", { name: "Changed inside only" });
    expect(within(inside).getByRole("button", { name: "Open src/c.py, line 7" })).toBeInTheDocument();
    expect(screen.getByText(/tests\/test_c\.py/)).toBeInTheDocument();
  });

  it.each([
    ["missing", { missing: 3 }, "Not looked at: 3 files for lack of time."],
    ["untracked", { untracked: 1 }, "Not looked at: 1 untracked file."],
    ["not read", { not_read: ["big.py"] }, "Not looked at: 1 file RIP could not read (big.py)."],
    [
      "read in part",
      { partly_read: ["a.ts"] },
      "Read only in part, or with an import RIP could not follow: 1 file",
    ],
    ["not compared", { not_compared: ["bad.py"], not_read: ["bad.py"] }, "Changed files RIP could not compare: bad.py"],
  ])("speaks only of the files RIP looked at: %s", (_, data, said) => {
    show(data);

    expect(
      screen.getByText("In the files RIP looked at, nothing removed is still used, and no call needs to change."),
    ).toBeInTheDocument();
    expect(screen.getByText(said)).toBeInTheDocument();
  });

  it("says that nothing was looked for, and why", () => {
    show({ not_looked_for: "RIP could not compare any changed file", not_compared: ["bad.py"] });

    expect(
      screen.getByText("Not looked for, because RIP could not compare any changed file."),
    ).toBeInTheDocument();
    expect(screen.queryByText(/nothing removed/i)).toBeNull();
    expect(screen.getByText(SENTENCE)).toBeInTheDocument();
  });

  it("does not call a list incomplete when there was nothing to look for", () => {
    show({ not_looked_for: "no Python, TypeScript or JavaScript file is staged" });

    expect(screen.queryByText(SENTENCE)).toBeNull();
  });

  it("says what it could not check or follow, and names more than three on request", () => {
    show({
      changed_aliases: ["tsconfig.json"],
      partly_read: ["a.ts"],
      not_followed: [{ path: "a.ts", line: 2 }, { path: "b.ts", line: 9 }],
      not_read: ["1.py", "2.py", "3.py", "4.py"],
    });

    expect(
      screen.getByText("Not checked: whether a change to import aliases broke an import (tsconfig.json)"),
    ).toBeInTheDocument();
    expect(
      screen.getByText("Read only in part, or with an import RIP could not follow: 2 files"),
    ).toBeInTheDocument();
    expect(
      screen.getByText("Not looked at: 4 files RIP could not read (1.py, 2.py, 3.py and 1 more)."),
    ).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Show all" }));
    expect(
      screen.getByText("Read only in part, or with an import RIP could not follow: a.ts, a.ts:2, b.ts:9"),
    ).toBeInTheDocument();
    expect(
      screen.getByText("Not looked at: 4 files RIP could not read (1.py, 2.py, 3.py, 4.py)."),
    ).toBeInTheDocument();
  });
});

it("says once that it did not run", () => {
  render(<Impact impact={{ error: "not run: a staged secret file already blocks this commit" }} root="A:/repo" />);

  expect(screen.getByText("Not run: a staged secret file already blocks this commit.")).toBeInTheDocument();
});

it("shows why there is no impact list, and claims nothing", () => {
  render(<Impact impact={{ error: "the impact list did not work (ValueError)" }} root="A:/repo" />);

  expect(screen.getByText("The impact list did not work (ValueError).")).toBeInTheDocument();
  expect(screen.queryByText(/nothing removed/i)).toBeNull();
  expect(screen.queryByText(SENTENCE)).toBeNull();
});
