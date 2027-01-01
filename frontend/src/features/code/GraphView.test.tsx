import { act, fireEvent, render, screen, within } from "@testing-library/react";
import { focusManager, QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { useState } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { api } from "@/lib/api/endpoints";
import { ApiError } from "@/lib/api/errors";
import { FILE_GRAPH_POLL_MS } from "@/lib/api/queries";
import type { FileGraph, GraphPlace } from "@/types/api";
import { GraphView } from "./GraphView";

vi.mock("@/lib/api/endpoints", () => ({
  api: { fileGraph: vi.fn() },
}));

const fileGraph = vi.mocked(api.fileGraph);

const NOTE = "This list may be incomplete: RIP cannot follow every call.";

function place(path: string, lines: number[], over: Partial<GraphPlace> = {}): GraphPlace {
  return { path, lines, names: ["ChatService"], is_test: false, ...over };
}

const service: FileGraph = {
  path: "chat/service.py",
  name: null,
  language: "python",
  definitions: ["ChatService", "ChatService.chat"],
  used_by: [
    place("api/routes/chat.py", [73, 165, 235]),
    place("dependencies/providers.py", [254]),
    place("tests/test_chat.py", [5, 9], { is_test: true }),
    place("tests/test_api.py", [12], { is_test: true }),
  ],
  uses: [
    place("citations/checker.py", [20], { names: ["CitationChecker"] }),
    place("indexing/retrieval_service.py", [31, 40], { names: ["RetrievalService", "Hit"] }),
  ],
  called_by: null,
  partly_read: false,
  complete: true,
  reading: false,
  outdated: false,
  files_missing: 0,
  truncated: false,
  note: NOTE,
  not_read: [],
};

const onOpen = vi.fn();

function Picking({ picked = null }: { picked?: string | null }) {
  const [name, setName] = useState(picked);
  return (
    <GraphView
      target={{ rootDirectory: "A:/repo", path: "chat/service.py", line: 1 }}
      name={name}
      onPick={setName}
      onOpen={onOpen}
    />
  );
}

function renderGraph(picked?: string) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <Picking picked={picked} />
    </QueryClientProvider>,
  );
}

/** Presses a button as the keyboard does: it has the focus. */
function press(name: string) {
  const button = screen.getByRole("button", { name });
  button.focus();
  fireEvent.click(button);
}

beforeEach(() => {
  fileGraph.mockReset();
  onOpen.mockReset();
});

describe("GraphView lists", () => {
  it("counts the places outside tests, folds the tests, and lists what the file uses", async () => {
    fileGraph.mockResolvedValue(service);
    renderGraph();

    const usedBy = await screen.findByRole("region", {
      name: "Used by 4 places (may be incomplete)",
    });
    const tests = within(usedBy).getByRole("group");
    expect(within(tests).getByText("Tests: 2 files (not counted above)")).toBeInTheDocument();
    expect(tests).not.toHaveAttribute("open");
    expect(within(tests).getAllByText(/^Open|^\d+$/)).toHaveLength(3);
    const all = within(usedBy).getAllByText(/^\d+$/);
    expect(all.filter((line) => !tests.contains(line))).toHaveLength(4);

    const uses = screen.getByRole("region", { name: "Uses 2 project files" });
    expect(within(uses).getAllByRole("listitem")).toHaveLength(2);
    expect(within(uses).getByText("RetrievalService, Hit")).toBeInTheDocument();
    expect(screen.getByText(NOTE)).toBeInTheDocument();
  });

  it("opens a place at its line, and a used definition where it begins", async () => {
    fileGraph.mockResolvedValue(service);
    renderGraph();

    fireEvent.click(
      await screen.findByRole("button", { name: "Open api/routes/chat.py at line 165" }),
    );
    expect(onOpen).toHaveBeenLastCalledWith("api/routes/chat.py", 165);

    fireEvent.click(screen.getByRole("button", { name: "Open citations/checker.py at line 20" }));
    expect(onOpen).toHaveBeenLastCalledWith("citations/checker.py", 20);
  });

  it("folds the test code among what a file uses, such as a fake of a base class", async () => {
    fileGraph.mockResolvedValue({
      ...service,
      uses: [...service.uses, place("tests/test_chat.py", [155], { is_test: true })],
    });
    renderGraph();

    const uses = await screen.findByRole("region", { name: "Uses 2 project files" });
    const tests = within(uses).getByRole("group");
    expect(within(tests).getByText("Tests: 1 file (not counted above)")).toBeInTheDocument();
    expect(
      within(tests).getByLabelText("Open tests/test_chat.py at line 155"),
    ).toBeInTheDocument();
  });

  it("marks the files that only import it, and those it only imports", async () => {
    fileGraph.mockResolvedValue({
      ...service,
      used_by: [...service.used_by, place("chat/__init__.py", [1], { names: [] })],
      uses: [...service.uses, place("lib/index.ts", [1], { names: [] })],
    });
    renderGraph();

    const usedBy = await screen.findByRole("region", {
      name: "Used by 5 places (may be incomplete)",
    });
    const uses = screen.getByRole("region", { name: "Uses 3 project files" });
    for (const [region, path, mark] of [
      [usedBy, "chat/__init__.py", "only imports it"],
      [uses, "lib/index.ts", "only imported"],
    ] as const) {
      const marked = within(region).getByText(mark).closest("li") as HTMLElement;
      expect(within(marked).getByText(path)).toBeInTheDocument();
      expect(within(marked).getByLabelText(`Open ${path} at line 1`)).toBeInTheDocument();
    }
  });

  it("does not read as unused when a file is only imported", async () => {
    fileGraph.mockResolvedValue({
      ...service,
      definitions: [],
      used_by: [place("app/main.py", [3], { names: [] })],
      uses: [place("app/errors.py", [1], { names: [] })],
    });
    renderGraph();

    expect(await screen.findByText("Used by 1 place (may be incomplete)")).toBeInTheDocument();
    expect(screen.getByText("only imports it")).toBeInTheDocument();
    expect(screen.getByText("Uses 1 project file")).toBeInTheDocument();
    expect(screen.queryByText(/No use/)).not.toBeInTheDocument();
  });

  it("says when only tests were found", async () => {
    fileGraph.mockResolvedValue({
      ...service,
      used_by: [place("tests/test_chat.py", [5], { is_test: true })],
    });
    renderGraph();

    expect(
      await screen.findByText("No use found outside tests. That does not mean there is none."),
    ).toBeInTheDocument();
    expect(screen.getByText("Tests: 1 file")).toBeInTheDocument();
  });

  it("never says that nothing uses a file", async () => {
    fileGraph.mockResolvedValue({ ...service, used_by: [], uses: [] });
    renderGraph();

    expect(
      await screen.findByText("No use found. That does not mean there is none."),
    ).toBeInTheDocument();
    expect(
      screen.getByText("No use of other project code found. That does not mean there is none."),
    ).toBeInTheDocument();
    expect(screen.queryByText(/ 0 /)).not.toBeInTheDocument();
    expect(screen.getByText(NOTE)).toBeInTheDocument();
  });

  it("names the framework that calls it instead", async () => {
    fileGraph.mockResolvedValue({ ...service, used_by: [], called_by: "@router.post" });
    renderGraph();

    expect(await screen.findByText("Called by the framework (@router.post).")).toBeInTheDocument();
    expect(screen.queryByText(/^No use found\./)).not.toBeInTheDocument();
  });

  it("shows that the lists were cut", async () => {
    fileGraph.mockResolvedValue({ ...service, truncated: true });
    renderGraph();

    expect(
      await screen.findByText("Used by at least 4 places (may be incomplete)"),
    ).toBeInTheDocument();
    expect(screen.getByText("Uses at least 2 project files")).toBeInTheDocument();
    expect(
      screen.getByText("There is more than is listed: at most 200 places each way, and 1,000 names."),
    ).toBeInTheDocument();
  });

  it("lists what was not read", async () => {
    fileGraph.mockResolvedValue({ ...service, not_read: ["big.py", "src/x.ts: ./gone"] });
    renderGraph();

    expect(await screen.findByText("Not read or not followed: 2")).toBeInTheDocument();
    expect(screen.getByText("src/x.ts: ./gone")).toBeInTheDocument();
  });

  it("does not give the 20 that fit as the whole number not read", async () => {
    fileGraph.mockResolvedValue({
      ...service,
      not_read: Array.from({ length: 20 }, (_, index) => `big${index}.py`),
    });
    renderGraph();

    expect(await screen.findByText("Not read or not followed: 20 or more")).toBeInTheDocument();
  });
});

describe("GraphView states", () => {
  it("loads", () => {
    fileGraph.mockReturnValue(new Promise(() => {}));
    renderGraph();

    expect(screen.getByText("Loading graph")).toBeInTheDocument();
    expect(screen.getByRole("status")).toHaveTextContent("Loading the graph.");
  });

  it("shows an error and tries again", async () => {
    fileGraph.mockRejectedValueOnce(new ApiError("The graph broke", 404));
    renderGraph();
    expect(await screen.findByText("The graph broke")).toBeInTheDocument();
    expect(screen.getByRole("status")).toHaveTextContent(
      "The graph could not be loaded. The graph broke",
    );

    fileGraph.mockResolvedValue(service);
    press("Try again");

    expect(await screen.findByText(/Used by 4 places/)).toBeInTheDocument();
    expect(screen.getByRole("status")).toBeEmptyDOMElement();
    // The button is gone; the focus waits at the graph.
    expect(screen.getByRole("group", { name: "Graph" })).toHaveFocus();
  });

  it("says that a language is not covered, with no lists", async () => {
    fileGraph.mockResolvedValue({
      ...service,
      language: null,
      definitions: [],
      used_by: [],
      uses: [],
    });
    renderGraph();

    expect(await screen.findByText("This language is not covered")).toBeInTheDocument();
    expect(screen.queryByText(/No use/)).not.toBeInTheDocument();
    expect(screen.queryByLabelText("Show")).not.toBeInTheDocument();
  });

  it("says that a file was not read, or not all of it", async () => {
    fileGraph.mockResolvedValue({ ...service, partly_read: true });
    renderGraph();

    expect(await screen.findByText(/^RIP could not read all of this file/)).toBeInTheDocument();
  });
});

describe("GraphView picker", () => {
  it("asks for the picked name, and keeps the picker while it loads", async () => {
    fileGraph.mockResolvedValue(service);
    renderGraph();
    const picker = await screen.findByLabelText("Show");
    expect(within(picker).getAllByRole("option").map((option) => option.textContent)).toEqual([
      "Whole file",
      "ChatService",
      "ChatService.chat",
    ]);

    let answer: (graph: FileGraph) => void = () => {};
    fileGraph.mockReturnValue(new Promise((resolve) => (answer = resolve)));
    fireEvent.change(picker, { target: { value: "ChatService.chat" } });

    expect(fileGraph).toHaveBeenLastCalledWith("A:/repo", "chat/service.py", "ChatService.chat");
    expect(screen.getByLabelText("Show")).toBe(picker);
    // The whole file's places are not those of the name.
    expect(screen.queryByText(/Used by/)).not.toBeInTheDocument();
    expect(screen.getByText("Loading graph")).toBeInTheDocument();

    await act(async () =>
      answer({ ...service, name: "ChatService.chat", used_by: [place("api/x.py", [3])] }),
    );
    expect(
      await screen.findByText("Used by 1 place (may be incomplete)"),
    ).toBeInTheDocument();
  });

  it("leads back to the whole file when the picked name is gone", async () => {
    fileGraph.mockImplementation(async (_root, _path, name) => {
      if (name !== null) throw new ApiError(`${name} is not in chat/service.py`, 404);
      return service;
    });
    renderGraph();
    fireEvent.change(await screen.findByLabelText("Show"), { target: { value: "ChatService" } });

    expect(await screen.findByText("ChatService is not in chat/service.py")).toBeInTheDocument();
    expect(screen.getByLabelText("Show")).toHaveDisplayValue("ChatService");
    press("Show whole file");
    expect(screen.getByRole("group", { name: "Graph" })).toHaveFocus();

    expect(await screen.findByText(/Used by 4 places/)).toBeInTheDocument();
    expect(screen.getByLabelText("Show")).toHaveDisplayValue("Whole file");
  });
});

describe("GraphView opened again with a picked name", () => {
  it("keeps the picker while the whole file loads", async () => {
    fileGraph.mockRejectedValue(new ApiError("ChatService is not in chat/service.py", 404));
    renderGraph("ChatService");
    await screen.findByText("ChatService is not in chat/service.py");

    fileGraph.mockReturnValue(new Promise(() => {}));
    const picker = screen.getByLabelText("Show");
    picker.focus();
    fireEvent.change(picker, { target: { value: "" } });

    expect(screen.getByLabelText("Show")).toHaveFocus();
  });
});

describe("GraphView while the project is read", () => {
  beforeEach(() => {
    vi.useFakeTimers();
    // jsdom is not "visible", and polling pauses in a background tab.
    focusManager.setFocused(true);
  });

  afterEach(() => {
    vi.useRealTimers();
    focusManager.setFocused(undefined);
  });

  // An answer is drawn a moment after it arrives.
  const wait = (ms: number) => act(() => vi.advanceTimersByTimeAsync(ms + 10));
  const partial = { ...service, complete: false, reading: true, files_missing: 120 };

  it("says how many files are left, and asks again until it is complete", async () => {
    fileGraph.mockResolvedValue(partial);
    renderGraph();
    await wait(0);
    expect(screen.getByRole("status")).toHaveTextContent("Reading the project: 120 files to go.");
    expect(screen.getByText(/Used by 4 places/)).toBeInTheDocument();

    fileGraph.mockResolvedValue({ ...partial, files_missing: 1 });
    await wait(FILE_GRAPH_POLL_MS);
    expect(screen.getByRole("status")).toHaveTextContent("Reading the project: 1 file to go.");

    fileGraph.mockResolvedValue(service);
    await wait(FILE_GRAPH_POLL_MS);
    expect(screen.getByRole("status")).toBeEmptyDOMElement();
    expect(fileGraph).toHaveBeenCalledTimes(3);

    await wait(FILE_GRAPH_POLL_MS * 5);
    expect(fileGraph).toHaveBeenCalledTimes(3);
  });

  it("asks once about a project that RIP will not read further, and says what is missing", async () => {
    fileGraph.mockResolvedValue({ ...service, complete: false, files_missing: 1 });
    renderGraph();
    await wait(0);

    expect(
      screen.getByText(
        "RIP did not read all files of this project, so uses in the other files are missing here.",
      ),
    ).toBeInTheDocument();
    expect(screen.queryByText(/to go/)).not.toBeInTheDocument();
    await wait(FILE_GRAPH_POLL_MS * 5);
    expect(fileGraph).toHaveBeenCalledTimes(1);
  });

  it("says that an answer may be from before an edit, and looks again only when asked", async () => {
    fileGraph.mockResolvedValue({ ...service, outdated: true });
    renderGraph();
    await wait(0);
    const sentence = "RIP has not finished reading the files again. This may be from before your last edit.";
    expect(screen.getByRole("status")).toHaveTextContent(sentence);
    expect(screen.getByText(/Used by 4 places/)).toBeInTheDocument();
    await wait(FILE_GRAPH_POLL_MS * 5);
    expect(fileGraph).toHaveBeenCalledTimes(1);

    let answer: (graph: FileGraph) => void = () => {};
    fileGraph.mockReturnValue(new Promise((resolve) => (answer = resolve)));
    press("Look again");
    await wait(0);
    expect(screen.getByRole("status")).toHaveTextContent("Loading the graph.");
    fireEvent.click(screen.getByRole("button", { name: "Look again" }));
    await wait(0);
    expect(fileGraph).toHaveBeenCalledTimes(2);

    answer(service);
    await wait(0);
    expect(screen.queryByRole("button", { name: "Look again" })).not.toBeInTheDocument();
    expect(screen.getByRole("status")).toBeEmptyDOMElement();
    expect(screen.getByRole("group", { name: "Graph" })).toHaveFocus();
  });

  it("tries again with the focus kept when a refresh failed", async () => {
    fileGraph.mockResolvedValue(partial);
    renderGraph();
    await wait(0);
    fileGraph.mockRejectedValue(new ApiError("The folder is gone", 404));
    await wait(FILE_GRAPH_POLL_MS);

    fileGraph.mockReturnValue(new Promise(() => {}));
    press("Try again");
    await wait(0);
    expect(document.body).not.toHaveFocus();
    expect(screen.getByRole("status")).toHaveTextContent("Loading the graph.");
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    await wait(0);
    expect(fileGraph).toHaveBeenCalledTimes(3);
  });

  it("stops asking after an error, and starts again with Try again", async () => {
    fileGraph.mockResolvedValue(partial);
    renderGraph();
    await wait(0);

    fileGraph.mockRejectedValue(new ApiError("The folder is gone", 404));
    await wait(FILE_GRAPH_POLL_MS);
    expect(screen.getByText("The folder is gone")).toBeInTheDocument();
    await wait(FILE_GRAPH_POLL_MS * 5);
    expect(fileGraph).toHaveBeenCalledTimes(2);

    fileGraph.mockResolvedValue(partial);
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    await wait(0);
    expect(screen.getByText(/Used by 4 places/)).toBeInTheDocument();
    await wait(FILE_GRAPH_POLL_MS);
    expect(fileGraph).toHaveBeenCalledTimes(4);
  });

  it("stops asking when it is no longer shown", async () => {
    fileGraph.mockResolvedValue(partial);
    const { unmount } = renderGraph();
    await wait(0);

    unmount();
    await wait(FILE_GRAPH_POLL_MS * 5);
    expect(fileGraph).toHaveBeenCalledTimes(1);
  });
});
