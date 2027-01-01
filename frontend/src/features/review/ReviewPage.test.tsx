import { act, fireEvent, render, screen, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { StreamError } from "@/lib/sse/sseClient";
import { useProjectStore } from "@/stores/projectStore";
import { useUiStore } from "@/stores/uiStore";
import { ReviewPage } from "./ReviewPage";

type Options = {
  onMessage: (message: string) => void;
  onEvent?: (event: string, data: string) => void;
  onError?: (error: Error) => void;
  onDone?: () => void;
};

const mocks = vi.hoisted(() => ({
  options: null as Options | null,
  path: "",
  close: vi.fn(),
  starts: 0,
}));

vi.mock("@/lib/sse/sseClient", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/sse/sseClient")>()),
  createSseClient: (path: string, options: Options) => {
    mocks.options = options;
    mocks.path = path;
    mocks.starts += 1;
    return { close: mocks.close };
  },
}));

const CHECKS = {
  findings: [
    {
      check_id: "debug-print",
      path: "src/a.py",
      line: 4,
      side: "added",
      message: "A print call is left in.",
      informational: false,
      accepted: false,
      self_accepted: false,
      reason: null,
      blocks: false,
    },
  ],
  checked_files: 2,
  changed_lines: 9,
  not_checked: {},
  not_read: {},
  keys_only_tests: 0,
  import_rules_and_keys: [],
  import_rules_only: [],
  generated: [],
  long_lines: [],
  long_lines_skipped: 0,
  not_run: [],
  not_followed: [],
  seconds: 0.1,
};

const IMPACT = {
  items: [
    {
      path: "src/tools.py",
      name: "count",
      what: "was removed",
      places: [
        {
          path: "src/caller.py",
          path_hidden: false,
          line: 1,
          inside: "",
          note: null,
          is_import: true,
          more_uses: 1,
        },
      ],
      more: 0,
      already_updated: 0,
      through: null,
      called_by: null,
    },
  ],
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
  may_be_incomplete: "This list may be incomplete: RIP cannot follow every call.",
};

const EXCERPT = {
  label: "E1",
  path: "src/very/long/path/to/module.py",
  start_line: 10,
  end_line: 14,
  removed_start: null,
  removed_end: null,
  text: " keep = 1\n-old = 2\n+new = 3\n--- dashes\n+++ plus",
};

const OPINION = {
  model: "qwen3:8b",
  runs_on: "this machine",
  changes: [
    { text: "Before: x was 1. Now: x is `2`.", labels: ["E1"], status: "cited", reason: null },
    { text: "It also did a thing <b>bold</b>.", labels: [], status: "unverified", reason: "missing" },
  ],
  problems: [
    {
      text: "It breaks the lookup",
      labels: ["E1"],
      status: "cited",
      reason: null,
      fails_when: "x is empty",
      second_look: "confirmed",
      explanation: "It does.",
    },
    {
      text: "Wrong guess",
      labels: ["E1"],
      status: "cited",
      reason: null,
      fails_when: "never",
      second_look: "rejected",
      explanation: "It cannot.",
    },
    {
      text: "Not looked at twice",
      labels: ["E1"],
      status: "cited",
      reason: null,
      fails_when: "sometimes",
      second_look: "not checked again",
      explanation: "",
    },
  ],
  excerpts: { E1: EXCERPT },
  files: ["src/a.py", "src/b.py"],
  left_out: [
    { path: "poetry.lock", reason: "lock file" },
    { path: "c.py", reason: "the model's answer could not be read" },
  ],
  seconds: 41.4,
  changed_in_working_copy: ["E1"],
};

function send(event: string, data: unknown) {
  act(() => mocks.options!.onEvent!(event, JSON.stringify(data)));
}

function start() {
  fireEvent.click(screen.getByRole("button", { name: "Review staged changes" }));
}

beforeEach(() => {
  mocks.options = null;
  mocks.path = "";
  mocks.starts = 0;
  mocks.close.mockClear();
  useUiStore.setState({ codePanel: null, codePanelMaximized: false, codePanelOpenCount: 0 });
  useProjectStore.setState({
    activeProject: { name: "p", root_directory: "A:/repo" },
  } as never);
});

describe("ReviewPage before a review", () => {
  it("says what it does and that nothing is blocked or changed", () => {
    render(<ReviewPage />);

    expect(screen.getByRole("heading", { level: 1, name: "Review" })).toBeInTheDocument();
    expect(screen.getByText(/pattern checks run first/i)).toBeInTheDocument();
    expect(screen.getByText(/can be wrong/i)).toBeInTheDocument();
    expect(screen.getByText(/about a minute on a laptop/i)).toBeInTheDocument();
    expect(screen.getByText(/nothing is blocked or changed/i)).toBeInTheDocument();
  });

  it("asks for a project when none is open, with no button", () => {
    useProjectStore.setState({ activeProject: null } as never);
    render(<ReviewPage />);

    expect(screen.getByText("No project open")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Review staged changes" })).toBeNull();
  });

  it("starts the stream for the open project", () => {
    render(<ReviewPage />);
    start();

    expect(mocks.path).toBe("/review/staged/stream?root_directory=A%3A%2Frepo");
    expect(screen.getByRole("button", { name: "Stop" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Review staged changes" })).toBeNull();
  });
});

describe("ReviewPage while it runs", () => {
  it("shows the pattern findings as soon as they arrive, then progress in a polite live region", () => {
    render(<ReviewPage />);
    start();
    send("checks", CHECKS);

    expect(screen.getByText("debug-print")).toBeInTheDocument();
    expect(screen.getByText("A print call is left in.")).toBeInTheDocument();

    send("progress", { phase: "reading", number: 1, total: 3 });
    const status = screen.getByRole("status");
    expect(status).toHaveAttribute("aria-live", "polite");
    expect(status).toHaveTextContent("Reading part 1 of 3…");

    send("progress", { phase: "checking", number: 1, total: 2 });
    expect(screen.getByRole("status")).toHaveTextContent("Checking problem 1 of 2…");
  });

  it("names the checks that did not run, above the finding count", () => {
    render(<ReviewPage />);
    start();
    send("checks", {
      ...CHECKS,
      findings: [],
      not_run: [
        { check: "weakened tests and errors", reason: "RuntimeError" },
        { check: "file counts", reason: "ValueError" },
      ],
    });

    const first = screen.getByText("Did not run: weakened tests and errors (RuntimeError)");
    const count = screen.getByText(/^0 findings\. Checked/);
    expect(screen.getByText("Did not run: file counts (ValueError)")).toBeInTheDocument();
    expect(first.compareDocumentPosition(count) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  });

  it("shows the impact between the checks and the opinion, and keeps it after the opinion closes the stream", () => {
    render(<ReviewPage />);
    start();
    send("checks", CHECKS);
    expect(screen.getByRole("status")).toHaveTextContent("Looking for what the change may have broken…");

    send("impact", IMPACT);
    expect(screen.getByRole("heading", { name: "Check these" })).toBeInTheDocument();
    expect(screen.getByRole("status")).toHaveTextContent("Waiting for the model…");

    send("opinion", OPINION);
    expect(mocks.close).toHaveBeenCalled();
    const headings = screen.getAllByRole("heading", { level: 2 }).map((heading) => heading.textContent);
    expect(headings.slice(0, 2)).toEqual(["Pattern findings", "Check these"]);
    expect(headings.length).toBeGreaterThan(2);

    fireEvent.click(screen.getByRole("button", { name: "Open src/caller.py, line 1" }));
    expect(useUiStore.getState().codePanel).toMatchObject({ path: "src/caller.py", line: 1 });
  });

  it("keeps the impact after an error ends the stream", () => {
    render(<ReviewPage />);
    start();
    send("checks", CHECKS);
    send("impact", IMPACT);
    send("error", { status: 500, detail: "Ollama is not running." });

    expect(screen.getByRole("alert")).toHaveTextContent("Ollama is not running.");
    expect(screen.getByRole("button", { name: "Open src/caller.py, line 1" })).toBeInTheDocument();
  });

  it("goes on to the opinion when there is no impact list", () => {
    render(<ReviewPage />);
    start();
    send("checks", CHECKS);
    send("impact", { error: "the impact list did not work (ValueError)" });
    send("opinion", OPINION);

    expect(screen.getByText("The impact list did not work (ValueError).")).toBeInTheDocument();
    expect(screen.getByText("debug-print")).toBeInTheDocument();
    expect(screen.getByText(/Opinion of qwen3:8b/)).toBeInTheDocument();
  });

  it("says nothing about checks that did not run when all of them ran", () => {
    render(<ReviewPage />);
    start();
    send("checks", CHECKS);

    expect(screen.queryByText(/Did not run/)).toBeNull();
  });

  it("opens the code panel at a finding's place", () => {
    render(<ReviewPage />);
    start();
    send("checks", CHECKS);

    fireEvent.click(screen.getByRole("button", { name: /Open src\/a\.py, line 4/ }));

    expect(useUiStore.getState().codePanel).toMatchObject({
      rootDirectory: "A:/repo",
      path: "src/a.py",
      line: 4,
    });
  });

  it("stops the stream, keeps what arrived and offers a new review", () => {
    render(<ReviewPage />);
    start();
    send("checks", CHECKS);

    fireEvent.click(screen.getByRole("button", { name: "Stop" }));

    expect(mocks.close).toHaveBeenCalled();
    expect(screen.getByText("debug-print")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Review staged changes" })).toBeInTheDocument();
  });

  it("stops the review when the page is left", () => {
    const { unmount } = render(<ReviewPage />);
    start();
    unmount();

    expect(mocks.close).toHaveBeenCalled();
  });

  it("forgets the result when another project is chosen", () => {
    render(<ReviewPage />);
    start();
    send("checks", CHECKS);

    act(() =>
      useProjectStore.setState({
        activeProject: { name: "q", root_directory: "A:/other" },
      } as never),
    );

    expect(mocks.close).toHaveBeenCalled();
    expect(screen.queryByText("debug-print")).toBeNull();
    expect(screen.getByRole("button", { name: "Review staged changes" })).toBeInTheDocument();
  });

  it("ignores events of a review that was stopped", () => {
    render(<ReviewPage />);
    start();
    const old = mocks.options!;
    fireEvent.click(screen.getByRole("button", { name: "Stop" }));

    act(() => old.onEvent!("checks", JSON.stringify(CHECKS)));

    expect(screen.queryByText("debug-print")).toBeNull();
  });
});

describe("ReviewPage late events", () => {
  it("ignores an opinion and the end of a replaced run after a restart", () => {
    render(<ReviewPage />);
    start();
    const old = mocks.options!;
    fireEvent.click(screen.getByRole("button", { name: "Stop" }));
    start();

    act(() => old.onEvent!("opinion", JSON.stringify(OPINION)));
    act(() => old.onDone!());

    expect(screen.queryByText(/^Opinion of/)).toBeNull();
    expect(screen.queryByRole("alert")).toBeNull();
    expect(screen.getByRole("button", { name: "Stop" })).toBeInTheDocument();
  });

  it("ignores an event after another project was chosen", () => {
    render(<ReviewPage />);
    start();
    const old = mocks.options!;
    act(() =>
      useProjectStore.setState({
        activeProject: { name: "q", root_directory: "A:/other" },
      } as never),
    );

    act(() => old.onEvent!("checks", JSON.stringify(CHECKS)));
    act(() => old.onEvent!("opinion", JSON.stringify(OPINION)));

    expect(screen.queryByText("debug-print")).toBeNull();
    expect(screen.queryByText(/^Opinion of/)).toBeNull();
  });

  it("ignores an error and the end of the stream after Stop", () => {
    render(<ReviewPage />);
    start();
    send("checks", CHECKS);
    const old = mocks.options!;
    fireEvent.click(screen.getByRole("button", { name: "Stop" }));

    act(() => old.onError!(new Error("late")));
    act(() => old.onDone!());
    act(() => old.onEvent!("error", JSON.stringify({ status: 500, detail: "late" })));

    expect(screen.queryByRole("alert")).toBeNull();
    expect(screen.getByRole("status")).toHaveTextContent("Review stopped.");
  });

  it("takes in nothing after the review has finished", () => {
    render(<ReviewPage />);
    start();
    send("checks", CHECKS);
    send("opinion", OPINION);
    const finished = mocks.options!;

    act(() => finished.onEvent!("error", JSON.stringify({ status: 500, detail: "late" })));
    act(() => finished.onDone!());

    expect(screen.queryByRole("alert")).toBeNull();
    expect(screen.getByRole("status")).toHaveTextContent("Review finished.");
  });
});

describe("ReviewPage opinion", () => {
  function finish() {
    render(<ReviewPage />);
    start();
    send("checks", CHECKS);
    send("opinion", OPINION);
    act(() => mocks.options!.onDone!());
  }

  it("shows the parts in order with the command's sentences", () => {
    finish();

    const text = document.body.textContent ?? "";
    const order = [
      "debug-print",
      "Opinion of qwen3:8b on this machine. It saw only the staged changes. It can be wrong.",
      "What changed — check that you meant each of these",
      "Possible problems",
      "Show 3 possible problems",
      "Reviewed 2 files in 41 s.",
    ].map((part) => text.indexOf(part));

    expect(order.every((index) => index >= 0)).toBe(true);
    expect([...order].sort((a, b) => a - b)).toEqual(order);
    expect(screen.getByRole("heading", { name: "What changed — check that you meant each of these" })).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Possible problems" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Review staged changes" })).toBeInTheDocument();
  });

  it("shows what was not reviewed and the files without a clear answer", () => {
    finish();

    expect(screen.getByText(/Not reviewed: poetry\.lock \(lock file\)/)).toBeInTheDocument();
    expect(screen.getByText("No clear answer about problems in: c.py")).toBeInTheDocument();
  });

  it("marks a problem that was not checked a second time", () => {
    finish();
    fireEvent.click(screen.getByRole("button", { name: "Show 3 possible problems" }));

    expect(screen.getByText(/Not looked at twice/).parentElement).toHaveTextContent(
      "(not checked a second time)",
    );
    expect(screen.getByText(/Fails when: x is empty/)).toBeInTheDocument();
    expect(screen.getByText(/Second look: confirmed\. It does\./)).toBeInTheDocument();
  });

  it("hides the problems by default and shows every one on request", () => {
    render(<ReviewPage />);
    start();
    send("checks", CHECKS);
    send("opinion", { ...OPINION, problems: OPINION.problems.slice(0, 2) });

    expect(screen.queryByText("It breaks the lookup")).toBeNull();
    expect(screen.queryByText("Wrong guess")).toBeNull();
    expect(screen.queryByText(/Fails when: x is empty/)).toBeNull();
    expect(screen.queryByRole("heading", { name: /Possible problems \(/ })).toBeNull();
    expect(
      screen.getByText(
        "Possible problems are hidden by default: in RIP's tests the model raised them on many correct changes too.",
      ),
    ).toBeInTheDocument();
    expect(
      screen.getByText(
        "The model raised 2 possible problems: 1 confirmed by its second look, 1 rejected, 0 not checked.",
      ),
    ).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Show 2 possible problems" }));

    expect(screen.getByText("It breaks the lookup")).toBeInTheDocument();
    expect(screen.getByText("Wrong guess")).toBeInTheDocument();
    expect(screen.getByText(/rejected in the second look/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Show 2 possible problems/ })).toBeNull();
    expect(screen.queryByText(/hidden by default/)).toBeNull();
  });

  it("opens the code panel at the cited lines, marked changed when the file changed", () => {
    finish();
    const button = screen.getAllByRole("button", {
      name: /Open src\/very\/long\/path\/to\/module\.py, lines 10 to 14/,
    })[0]!;

    expect(button).toHaveTextContent("changed");
    fireEvent.click(button);

    expect(useUiStore.getState().codePanel).toMatchObject({
      rootDirectory: "A:/repo",
      path: "src/very/long/path/to/module.py",
      line: 10,
      endLine: 14,
    });
  });

  it("marks a line without a valid citation as unverified, as chat does", () => {
    finish();

    expect(screen.getAllByText("unverified")).toHaveLength(1);
    expect(screen.getByLabelText(/^unverified: No citation/)).toBeInTheDocument();
  });

  it("shows model text as plain text, with backticked code in a code element", () => {
    finish();

    expect(screen.getByText("2", { selector: "code" })).toBeInTheDocument();
    expect(screen.getByText(/<b>bold<\/b>/)).toBeInTheDocument();
    expect(document.querySelector("b")).toBeNull();
  });

  it("shows a change with + and - lines and their marks", () => {
    finish();
    const change = screen.getAllByRole("button", { name: "Show change" })[0]!;

    expect(change).toHaveAttribute("aria-expanded", "false");
    fireEvent.click(change);

    expect(change).toHaveAttribute("aria-expanded", "true");
    const added = screen.getByText("+new = 3");
    const removed = screen.getByText("-old = 2");
    expect(added.className).toContain("bg-diff-add");
    expect(removed.className).toContain("bg-diff-remove");
    expect(screen.getByText("keep = 1").className).not.toContain("bg-diff");
    // A removed line that starts with dashes is still a removed line.
    expect(screen.getByText("--- dashes").className).toContain("bg-diff-remove");
    expect(screen.getByText("+++ plus").className).toContain("bg-diff-add");
  });

  it("gives an excerpt with a hidden path no button and says so", () => {
    render(<ReviewPage />);
    start();
    send("checks", CHECKS);
    send("opinion", {
      ...OPINION,
      problems: [],
      excerpts: { E1: { ...EXCERPT, path: null } },
      left_out: [],
    });

    expect(screen.queryByRole("button", { name: /^Open src\/very|^Open .*module\.py/ })).toBeNull();
    expect(screen.getAllByText("path hidden").length).toBeGreaterThan(0);
  });

  it("gives an excerpt of only removed lines no button", () => {
    render(<ReviewPage />);
    start();
    send("checks", CHECKS);
    send("opinion", {
      ...OPINION,
      problems: [],
      excerpts: {
        E1: {
          ...EXCERPT,
          start_line: null,
          end_line: null,
          removed_start: 5,
          removed_end: 6,
          text: "-gone = 1\n-gone = 2",
        },
      },
      left_out: [],
      changed_in_working_copy: [],
    });

    expect(screen.queryByRole("button", { name: /^Open src\/very|^Open .*module\.py/ })).toBeNull();
    expect(screen.getByText(/src\/very\/long\/path\/to\/module\.py:5-6 \(removed\)/)).toBeInTheDocument();
  });

  it("merges touching excerpts of one file into one button", () => {
    render(<ReviewPage />);
    start();
    send("checks", CHECKS);
    send("opinion", {
      ...OPINION,
      changes: [{ text: "Two parts.", labels: ["E1", "E2"], status: "cited", reason: null }],
      problems: [],
      excerpts: {
        E1: { ...EXCERPT, start_line: 1, end_line: 3 },
        E2: { ...EXCERPT, label: "E2", start_line: 4, end_line: 6 },
      },
      left_out: [],
      changed_in_working_copy: [],
    });

    expect(screen.getAllByRole("button", { name: /Open .*, lines 1 to 6/ })).toHaveLength(1);
  });

  it("says when no problem was reported, and when none survived", () => {
    render(<ReviewPage />);
    start();
    send("checks", CHECKS);
    send("opinion", { ...OPINION, problems: [], left_out: [] });
    expect(
      screen.getByText("The model reported no problem. That does not mean there is none."),
    ).toBeInTheDocument();
  });

  it("counts a single rejected problem as raised and rejected, with a button to show it", () => {
    render(<ReviewPage />);
    start();
    send("checks", CHECKS);
    send("opinion", { ...OPINION, problems: [OPINION.problems[1]], left_out: [] });

    expect(
      screen.getByText(
        "The model raised 1 possible problem: 0 confirmed by its second look, 1 rejected, 0 not checked.",
      ),
    ).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Show 1 possible problem" })).toBeInTheDocument();
    expect(screen.queryByText(/No possible problem survived/)).toBeNull();
  });

  it("has no show button when the model reported no problem", () => {
    render(<ReviewPage />);
    start();
    send("checks", CHECKS);
    send("opinion", { ...OPINION, problems: [], left_out: [] });

    expect(screen.queryByRole("button", { name: /Show \d+ possible problem/ })).toBeNull();
    expect(screen.queryByText(/hidden by default/)).toBeNull();
  });

  it("counts files without a clear answer, in the right number", () => {
    render(<ReviewPage />);
    start();
    send("checks", CHECKS);
    send("opinion", { ...OPINION, problems: [], left_out: [OPINION.left_out[1]] });

    expect(
      screen.getByText("The model gave no clear answer about problems in 1 file."),
    ).toBeInTheDocument();
  });
});

describe("ReviewPage states", () => {
  it("says nothing is staged", () => {
    render(<ReviewPage />);
    start();
    send("checks", { ...CHECKS, findings: [], checked_files: 0, changed_lines: 0 });
    send("opinion", {
      ...OPINION,
      model: "",
      runs_on: "",
      changes: [],
      problems: [],
      excerpts: {},
      files: [],
      left_out: [],
      changed_in_working_copy: [],
    });

    expect(screen.getByText("Nothing is staged")).toBeInTheDocument();
    expect(screen.queryByText(/^Opinion of/)).toBeNull();
  });

  it("does not say nothing is staged when the files could not be counted", () => {
    render(<ReviewPage />);
    start();
    send("checks", {
      ...CHECKS,
      findings: [],
      checked_files: 0,
      changed_lines: 0,
      not_run: [{ check: "file counts", reason: "RuntimeError" }],
    });
    send("opinion", {
      ...OPINION,
      changes: [],
      problems: [],
      excerpts: {},
      files: [],
      left_out: [],
      changed_in_working_copy: [],
    });

    expect(screen.queryByText("Nothing is staged")).toBeNull();
    expect(screen.getByText(/^Nothing to review/)).toBeInTheDocument();
  });

  it("says when staged files exist but none can be read by the model", () => {
    render(<ReviewPage />);
    start();
    send("checks", { ...CHECKS, findings: [] });
    send("opinion", {
      ...OPINION,
      model: "",
      runs_on: "",
      changes: [],
      problems: [],
      excerpts: {},
      files: [],
      left_out: [{ path: ".env", reason: "secret file" }],
      changed_in_working_copy: [],
    });

    expect(
      screen.getByText("Nothing to review: no staged changes the model can read."),
    ).toBeInTheDocument();
    expect(screen.getByText(/Not reviewed: \.env \(secret file\)/)).toBeInTheDocument();
  });

  it("says when the folder is not a git repository", () => {
    render(<ReviewPage />);
    start();
    act(() => mocks.options!.onError!(new StreamError(400, null)));

    expect(screen.getByText(/not the top folder of a git repository/i)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Try again" })).toBeInTheDocument();
  });

  it("shows the model's error as it is and keeps the pattern findings", () => {
    render(<ReviewPage />);
    start();
    send("checks", CHECKS);
    send("error", { status: 500, detail: "Ollama is not running on this machine." });

    expect(screen.getByText("Ollama is not running on this machine.")).toBeInTheDocument();
    expect(screen.getByText("debug-print")).toBeInTheDocument();
    expect(mocks.close).toHaveBeenCalled();
  });

  it("starts a new review on Try again, with the old result gone", () => {
    render(<ReviewPage />);
    start();
    send("checks", CHECKS);
    send("error", { status: 500, detail: "Ollama is not running on this machine." });

    fireEvent.click(screen.getByRole("button", { name: "Try again" }));

    expect(mocks.starts).toBe(2);
    expect(screen.queryByText("Ollama is not running on this machine.")).toBeNull();
    expect(screen.queryByText("debug-print")).toBeNull();
    expect(screen.getByRole("button", { name: "Stop" })).toBeInTheDocument();
  });

  it("shows the server's own message for a refused stream", () => {
    render(<ReviewPage />);
    start();
    act(() =>
      mocks.options!.onError!(new StreamError(400, "Open the top folder A:/top instead.")),
    );

    expect(screen.getByRole("alert")).toHaveTextContent("Open the top folder A:/top instead.");
  });

  it("says the pattern findings are still valid only when they arrived", () => {
    render(<ReviewPage />);
    start();
    act(() => mocks.options!.onDone!());
    expect(screen.getByRole("alert")).toHaveTextContent("The review stopped before it finished.");
    expect(screen.getByRole("alert")).not.toHaveTextContent("still valid");

    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    send("checks", CHECKS);
    act(() => mocks.options!.onDone!());
    expect(screen.getByRole("alert")).toHaveTextContent("The pattern findings above are still valid.");

    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    fireEvent.click(screen.getByRole("button", { name: "Stop" }));
    expect(screen.getByRole("status")).toHaveTextContent("Review stopped.");
    expect(screen.getByRole("status")).not.toHaveTextContent("still valid");
  });

  it("says the review stopped, with the findings still valid, after Stop", () => {
    render(<ReviewPage />);
    start();
    send("checks", CHECKS);
    fireEvent.click(screen.getByRole("button", { name: "Stop" }));

    expect(screen.getByRole("status")).toHaveTextContent(
      "Review stopped. The pattern findings above are still valid.",
    );
  });

  it("keeps one polite status region that says when the review finished", () => {
    render(<ReviewPage />);
    expect(screen.getAllByRole("status")).toHaveLength(1);
    start();
    send("checks", CHECKS);
    send("opinion", OPINION);

    expect(screen.getAllByRole("status")).toHaveLength(1);
    expect(screen.getByRole("status")).toHaveAttribute("aria-live", "polite");
    expect(screen.getByRole("status")).toHaveTextContent("Review finished.");
  });

  it("points aria-controls at the change only while it is shown", () => {
    render(<ReviewPage />);
    start();
    send("checks", CHECKS);
    send("opinion", OPINION);
    const button = screen.getAllByRole("button", { name: "Show change" })[0]!;

    expect(button).not.toHaveAttribute("aria-controls");
    fireEvent.click(button);
    const id = button.getAttribute("aria-controls")!;
    expect(document.getElementById(id)).not.toBeNull();
    fireEvent.click(button);
    expect(button).not.toHaveAttribute("aria-controls");
  });

  it("says when the stream ends without a result", () => {
    render(<ReviewPage />);
    start();
    send("checks", CHECKS);
    act(() => mocks.options!.onError!(new Error("network")));

    expect(screen.getByText(/The review stopped before it finished/)).toBeInTheDocument();
    expect(screen.getByText("debug-print")).toBeInTheDocument();
  });

  it("counts problems never checked as not checked, not as confirmed", () => {
    render(<ReviewPage />);
    start();
    send("checks", CHECKS);
    send("opinion", {
      ...OPINION,
      problems: [OPINION.problems[0], OPINION.problems[0], OPINION.problems[2]],
      left_out: [],
    });

    expect(
      screen.getByText(
        "The model raised 3 possible problems: 2 confirmed by its second look, 0 rejected, 1 not checked.",
      ),
    ).toBeInTheDocument();
    expect(screen.queryByText(/survived/)).toBeNull();
  });

  it("opens nothing for a finding on a removed line", () => {
    render(<ReviewPage />);
    start();
    send("checks", {
      ...CHECKS,
      findings: [{ ...CHECKS.findings[0], side: "removed", line: 7 }],
    });

    const row = screen.getByText("debug-print").closest("li")!;
    expect(within(row).queryByRole("button")).toBeNull();
    expect(row).toHaveTextContent("src/a.py:7");
    expect(row).toHaveTextContent("(removed)");
  });

  it("opens nothing for a file-level finding of a secret file", () => {
    render(<ReviewPage />);
    start();
    send("checks", {
      ...CHECKS,
      findings: [
        {
          ...CHECKS.findings[0],
          check_id: "RIP-S3",
          path: ".env",
          line: null,
          side: "file",
          message: "secret file is staged; its content was not read",
        },
      ],
    });

    const row = screen.getByText("RIP-S3").closest("li")!;
    expect(within(row).queryByRole("button")).toBeNull();
    expect(row).toHaveTextContent(".env");
  });

  it("opens nothing for a finding whose path was masked", () => {
    render(<ReviewPage />);
    start();
    send("checks", {
      ...CHECKS,
      findings: [{ ...CHECKS.findings[0], path: "src/sk-a1B…(36 chars).py", path_hidden: true }],
    });

    const row = screen.getByText("debug-print").closest("li")!;
    expect(within(row).queryByRole("button")).toBeNull();
    expect(row).toHaveTextContent("path hidden");
  });

  it("still opens an ordinary finding when the server says its path is not hidden", () => {
    render(<ReviewPage />);
    start();
    send("checks", {
      ...CHECKS,
      findings: [{ ...CHECKS.findings[0], path_hidden: false }],
    });

    expect(screen.getByRole("button", { name: /Open src\/a\.py, line 4/ })).toBeInTheDocument();
  });

  it("shows the lines the code checks skipped for being too long", () => {
    render(<ReviewPage />);
    start();
    send("checks", {
      ...CHECKS,
      long_lines: [
        { path: "bundle.js", line: 1 },
        { path: "src/a.py", line: 9 },
      ],
      long_lines_skipped: 2,
    });

    expect(
      screen.getByText("Checked for keys only (line over 1,000 characters): bundle.js:1, src/a.py:9"),
    ).toBeInTheDocument();
  });

  it("tells files checked for keys only from files nothing reads", () => {
    render(<ReviewPage />);
    start();
    send("checks", {
      ...CHECKS,
      not_checked: { ".go": 1, ".md": 2, ".png": 1, ".svg": 2 },
      not_read: { ".png": 1, ".svg": 1 },
      generated: ["dist/app.js"],
    });

    for (const text of [
      "Checked for keys only: 4 files (.go, .md, .svg) — no other rules for these files.",
      "Not checked: 2 files (.png, .svg) — not text, or part of RIP's own check rules.",
      "Checked for keys only (generated or minified): dist/app.js",
    ]) {
      expect(screen.getByText(text)).toBeInTheDocument();
    }
  });

  it("does not say keys only about what the import rules judged", () => {
    render(<ReviewPage />);
    start();
    send("checks", {
      ...CHECKS,
      generated: ["dist/app.js", "dist/other.js"],
      long_lines: [
        { path: "src/a.ts", line: 9 },
        { path: "src/b.ts", line: 1 },
      ],
      long_lines_skipped: 2,
      import_rules_and_keys: ["dist/app.js", "src/a.ts:9", "src/new.mts"],
      import_rules_only: ["backend/app/review/x.py"],
    });

    for (const text of [
      "Checked by the import rules, and otherwise for keys only: dist/app.js, src/a.ts:9, src/new.mts",
      "Checked by the import rules only: backend/app/review/x.py",
      "Checked for keys only (generated or minified): dist/other.js",
      "Checked for keys only (line over 1,000 characters): src/b.ts:1",
    ]) {
      expect(screen.getByText(text)).toBeInTheDocument();
    }
  });

  it("says what is checked in test files only when there are some", () => {
    const text = "In test files, only quoted or assigned values are checked for keys.";
    render(<ReviewPage />);
    start();
    send("checks", { ...CHECKS, not_checked: { ".txt": 1 } });
    expect(screen.queryByText(text)).not.toBeInTheDocument();

    send("checks", { ...CHECKS, not_checked: { ".txt": 1 }, keys_only_tests: 1 });
    expect(screen.getByText(text)).toBeInTheDocument();
  });

  it("lists each finding with its rule id, place and message", () => {
    render(<ReviewPage />);
    start();
    send("checks", CHECKS);

    const row = screen.getByText("debug-print").closest("li")!;
    expect(within(row).getByRole("button")).toHaveTextContent("src/a.py:4");
    expect(row).toHaveTextContent("A print call is left in.");
    expect(screen.getByText(/1 finding\b/)).toBeInTheDocument();
  });
});
