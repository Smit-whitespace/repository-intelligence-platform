import { act, fireEvent, render, screen } from "@testing-library/react";
import { focusManager, QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { api } from "@/lib/api/endpoints";
import { ApiError } from "@/lib/api/errors";
import { FILE_GRAPH_POLL_MS } from "@/lib/api/queries";
import { useUiStore, type CodeTarget } from "@/stores/uiStore";
import type { FileContent, FileGraph } from "@/types/api";
import { CodePanel } from "./CodePanel";
import type { MonacoViewProps } from "./MonacoView";

// Monaco never loads in jsdom: the view shows its props, and its buttons
// stand in for scrolling near either edge of the loaded lines.
const view = vi.hoisted(() => ({ fails: false }));

vi.mock("./MonacoView", () => ({
  default: ({
    value,
    firstLineNumber,
    revealLine,
    revealEndLine,
    language,
    onNearEdge,
  }: MonacoViewProps) => {
    if (view.fails) throw new Error("editor.create failed");
    return (
      <div>
        <pre
          data-first-line={firstLineNumber}
          data-reveal={revealLine ?? ""}
          data-reveal-end={revealEndLine ?? ""}
          data-language={language}
        >
          {value}
        </pre>
        <button type="button" onClick={() => onNearEdge("start")}>
          near start
        </button>
        <button type="button" onClick={() => onNearEdge("end")}>
          near end
        </button>
      </div>
    );
  },
}));

vi.mock("@/lib/api/endpoints", () => ({
  api: { readFile: vi.fn(), fileGraph: vi.fn() },
}));

const readFile = vi.mocked(api.readFile);
const fileGraph = vi.mocked(api.fileGraph);

const graph: FileGraph = {
  path: "src/a.py",
  name: null,
  language: "python",
  definitions: ["load"],
  used_by: [{ path: "src/b.py", lines: [7], names: ["load"], is_test: false }],
  uses: [],
  called_by: null,
  partly_read: false,
  complete: true,
  reading: false,
  outdated: false,
  files_missing: 0,
  truncated: false,
  note: "This list may be incomplete: RIP cannot follow every call.",
  not_read: [],
};

/** Lines `start`..`end` of a `total`-line file, each reading `line <n>`. */
function lines(start: number, end: number, total: number): FileContent {
  let content = "";
  for (let line = start; line <= end; line += 1) content += `line ${line}\n`;
  return {
    path: "src/a.py",
    start_line: start,
    end_line: end,
    total_lines: total,
    content,
    truncated: false,
    next_start_line: null,
  };
}

const target: CodeTarget = { rootDirectory: "A:/repo", path: "src/a.py", line: 3000 };

beforeEach(() => {
  readFile.mockReset();
  fileGraph.mockReset();
  fileGraph.mockImplementation(async (_root, path, name) => ({ ...graph, path, name }));
  view.fails = false;
  useUiStore.setState({ codePanel: null, codePanelMaximized: false, codePanelOpenCount: 0, codePanelTab: "code" });
});

function renderPanel(opened: CodeTarget = target) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={client}>
      <CodePanel />
    </QueryClientProvider>,
  );
  act(() => useUiStore.getState().openFile(opened));
}

/** A file whose every line reads `<version> <n>`. */
function version(name: string, total: number): FileContent {
  let content = "";
  for (let line = 1; line <= total; line += 1) content += `${name} ${line}
`;
  return { ...lines(1, total, total), content };
}

describe("CodePanel", () => {
  it("loads the window around the target line", async () => {
    readFile.mockResolvedValue(lines(2001, 4000, 9000));
    renderPanel();

    const code = await screen.findByText(/line 2001/);
    expect(readFile).toHaveBeenCalledWith("A:/repo", "src/a.py", 2001, 4000);
    expect(code).toHaveAttribute("data-first-line", "2001");
    expect(code).toHaveAttribute("data-language", "python");
    expect(screen.getByText("src/a.py")).toBeInTheDocument();
  });

  it("links the file and line for VS Code", async () => {
    readFile.mockResolvedValue(lines(2001, 4000, 9000));
    renderPanel();

    expect(await screen.findByRole("link", { name: /Open in editor/ })).toHaveAttribute(
      "href",
      "vscode://file/A:/repo/src/a.py:3000",
    );
  });

  it("says which lines are loaded when the file goes on beyond them", async () => {
    readFile.mockResolvedValue(lines(2001, 4000, 9000));
    renderPanel();

    expect(await screen.findByText("Lines 2001–4000 of 9000")).toBeInTheDocument();
  });

  it("joins the windows before and after the loaded lines", async () => {
    readFile.mockImplementation(async (_root, _path, start, end) =>
      lines(start, Math.min(end, 9000), 9000),
    );
    renderPanel();
    await screen.findByText("Lines 2001–4000 of 9000");

    fireEvent.click(screen.getByRole("button", { name: "near end" }));
    expect(await screen.findByText("Lines 2001–6000 of 9000")).toBeInTheDocument();
    expect(readFile).toHaveBeenLastCalledWith("A:/repo", "src/a.py", 4001, 6000);

    fireEvent.click(screen.getByRole("button", { name: "near start" }));
    expect(await screen.findByText("Lines 1–6000 of 9000")).toBeInTheDocument();
    expect(readFile).toHaveBeenLastCalledWith("A:/repo", "src/a.py", 1, 2000);

    const code = document.querySelector("pre");
    expect(code).toHaveAttribute("data-first-line", "1");
    expect(code?.textContent).toMatch(/^line 1\nline 2\n[\s\S]*\nline 6000$/);
  });

  it("closes", async () => {
    readFile.mockResolvedValue(lines(2001, 4000, 9000));
    renderPanel();

    fireEvent.click(await screen.findByRole("button", { name: "Close code panel" }));

    expect(useUiStore.getState().codePanel).toBeNull();
    expect(screen.queryByRole("complementary", { name: "Code panel" })).not.toBeInTheDocument();
  });

  it("toggles maximized", async () => {
    readFile.mockResolvedValue(lines(2001, 4000, 9000));
    renderPanel();
    const maximize = await screen.findByRole("button", { name: "Maximize code panel" });
    expect(maximize).toHaveAttribute("aria-pressed", "false");

    fireEvent.click(maximize);
    expect(maximize).toHaveAttribute("aria-pressed", "true");
    expect(useUiStore.getState().codePanelMaximized).toBe(true);

    fireEvent.click(maximize);
    expect(maximize).toHaveAttribute("aria-pressed", "false");
  });

  it("shows the backend's message when the file cannot be shown", async () => {
    readFile.mockRejectedValue(new ApiError("File is not text", 415));
    renderPanel();

    expect(await screen.findByText("File is not text")).toBeInTheDocument();
  });

  it("reads the file again when it is reopened after closing", async () => {
    const small = { ...target, line: 2 };
    readFile.mockResolvedValue(version("before", 3));
    renderPanel(small);
    await screen.findByText(/before 1/);

    act(() => useUiStore.getState().closeCodePanel());
    readFile.mockResolvedValue(version("after", 3));
    act(() => useUiStore.getState().openFile(small));

    expect(await screen.findByText(/after 1/)).toBeInTheDocument();
    expect(screen.queryByText(/before 1/)).not.toBeInTheDocument();
    expect(readFile).toHaveBeenCalledTimes(2);
  });

  it("reads the file again when the open file is opened again", async () => {
    const small = { ...target, line: 2 };
    readFile.mockResolvedValue(version("before", 3));
    renderPanel(small);
    await screen.findByText(/before 1/);

    readFile.mockResolvedValue(version("after", 3));
    act(() => useUiStore.getState().openFile({ ...small }));

    expect(await screen.findByText(/after 1/)).toBeInTheDocument();
    expect(screen.queryByText(/before 1/)).not.toBeInTheDocument();
    expect(readFile).toHaveBeenCalledTimes(2);
  });

  it("shows the file from the top when the line is past its end", async () => {
    readFile.mockImplementation(async (_root, _path, start) => {
      if (start > 2500) {
        throw new ApiError(`start_line ${start} is past the end: src/a.py has 2500 lines.`, 400);
      }
      return lines(1, 2000, 2500);
    });
    renderPanel({ ...target, line: 5000 });

    expect(await screen.findByText("Lines 1–2000 of 2500")).toBeInTheDocument();
    expect(readFile).toHaveBeenLastCalledWith("A:/repo", "src/a.py", 1, 2000);
    expect(screen.queryByText(/past the end/)).not.toBeInTheDocument();
  });

  it("treats a line before the first as the first line", async () => {
    readFile.mockResolvedValue(lines(1, 2000, 9000));
    renderPanel({ ...target, line: 0 });

    const code = await screen.findByText(/line 1/);
    expect(readFile).toHaveBeenCalledWith("A:/repo", "src/a.py", 1, 2000);
    expect(code).toHaveAttribute("data-reveal", "1");
    expect(screen.getByRole("link", { name: /Open in editor/ })).toHaveAttribute(
      "href",
      "vscode://file/A:/repo/src/a.py:1",
    );
  });

  it("highlights a range of lines from the target line to its end line", async () => {
    readFile.mockResolvedValue(lines(1, 2000, 9000));
    renderPanel({ ...target, line: 40, endLine: 51 });

    const code = await screen.findByText(/line 1/);
    expect(code).toHaveAttribute("data-reveal", "40");
    expect(code).toHaveAttribute("data-reveal-end", "51");
    expect(screen.getByRole("link", { name: /Open in editor/ })).toHaveAttribute(
      "href",
      "vscode://file/A:/repo/src/a.py:40",
    );
  });

  it("highlights no range when the target has no end line", async () => {
    readFile.mockResolvedValue(lines(1, 2000, 9000));
    renderPanel({ ...target, line: 40 });

    expect(await screen.findByText(/line 1/)).toHaveAttribute("data-reveal-end", "");
  });

  it("highlights no range when the end line is before the line", async () => {
    readFile.mockResolvedValue(lines(1, 2000, 9000));
    renderPanel({ ...target, line: 40, endLine: 30 });

    expect(await screen.findByText(/line 1/)).toHaveAttribute("data-reveal-end", "");
  });

  it("keeps a failing editor inside the panel", async () => {
    const consoleError = vi.spyOn(console, "error").mockImplementation(() => {});
    view.fails = true;
    readFile.mockResolvedValue(lines(2001, 4000, 9000));
    renderPanel();

    expect(await screen.findByText("The code view could not be shown")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Close code panel" })).toBeInTheDocument();
    consoleError.mockRestore();
  });
});

describe("CodePanel tabs", () => {
  const small = { ...target, line: 2 };
  const tab = (name: string) => screen.getByRole("tab", { name });
  const panel = (name: string) => screen.getByRole("tabpanel", { name });

  beforeEach(() => readFile.mockResolvedValue(version("text", 3)));

  it("starts on Code, and asks for the graph only when its tab is shown", async () => {
    renderPanel(small);
    await screen.findByText(/text 1/);

    expect(screen.getByRole("tablist", { name: "Code panel views" })).toBeInTheDocument();
    expect(tab("Code")).toHaveAttribute("aria-selected", "true");
    expect(fileGraph).not.toHaveBeenCalled();

    fireEvent.click(tab("Graph"));
    expect(await screen.findByText(/Used by 1 place/)).toBeInTheDocument();
    expect(fileGraph).toHaveBeenCalledWith("A:/repo", "src/a.py", null);
    expect(tab("Graph")).toHaveAttribute("aria-selected", "true");
    expect(panel("Code")).toHaveAttribute("inert");
    expect(panel("Graph")).not.toHaveAttribute("inert");
  });

  it("moves between the tabs with the arrow keys, Home and End", async () => {
    renderPanel(small);
    await screen.findByText(/text 1/);
    tab("Code").focus();
    expect(tab("Graph")).toHaveAttribute("tabindex", "-1");

    const press = (key: string) => fireEvent.keyDown(document.activeElement as Element, { key });
    for (const [key, name] of [
      ["ArrowRight", "Graph"],
      ["ArrowRight", "Code"],
      ["ArrowLeft", "Graph"],
      ["Home", "Code"],
      ["End", "Graph"],
    ]) {
      press(key);
      expect(tab(name)).toHaveFocus();
      expect(tab(name)).toHaveAttribute("aria-selected", "true");
      expect(tab(name)).toHaveAttribute("tabindex", "0");
    }
    await screen.findByText(/Used by 1 place/);
  });

  it("leaves the keys of the browser and the system alone", async () => {
    renderPanel(small);
    await screen.findByText(/text 1/);

    for (const held of [{ altKey: true }, { ctrlKey: true }, { metaKey: true }]) {
      expect(fireEvent.keyDown(tab("Code"), { key: "ArrowLeft", ...held })).toBe(true);
      expect(tab("Code")).toHaveAttribute("aria-selected", "true");
    }
  });

  it("stops asking for a graph that is still read when the Code tab is shown", async () => {
    vi.useFakeTimers();
    // jsdom is not "visible", and polling pauses in a background tab.
    focusManager.setFocused(true);
    try {
      const wait = (ms: number) => act(() => vi.advanceTimersByTimeAsync(ms + 10));
      fileGraph.mockResolvedValue({ ...graph, complete: false, reading: true, files_missing: 9 });
      renderPanel(small);
      fireEvent.click(tab("Graph"));
      await wait(0);
      await wait(FILE_GRAPH_POLL_MS);
      expect(fileGraph).toHaveBeenCalledTimes(2);

      fireEvent.click(tab("Code"));
      await wait(FILE_GRAPH_POLL_MS * 5);
      expect(fileGraph).toHaveBeenCalledTimes(2);
    } finally {
      vi.useRealTimers();
      focusManager.setFocused(undefined);
    }
  });

  it("keeps what the Code tab shows while the Graph tab is open", async () => {
    renderPanel(small);
    const code = await screen.findByText(/text 1/);

    fireEvent.click(tab("Graph"));
    await screen.findByText(/Used by 1 place/);
    fireEvent.click(tab("Code"));

    expect(screen.getByText(/text 1/)).toBe(code);
    expect(readFile).toHaveBeenCalledTimes(1);
  });

  it("opens a used line in the Code tab and keeps the focus in the panel", async () => {
    renderPanel(small);
    fireEvent.click(tab("Graph"));

    fireEvent.click(await screen.findByRole("button", { name: "Open src/b.py at line 7" }));

    expect(useUiStore.getState().codePanel).toEqual({
      rootDirectory: "A:/repo",
      path: "src/b.py",
      line: 7,
    });
    expect(tab("Code")).toHaveAttribute("aria-selected", "true");
    expect(tab("Code")).toHaveFocus();
    await screen.findByText(/text 1/);
  });

  it("keeps the picked name over a look at the code, and drops it with the file", async () => {
    renderPanel(small);
    fireEvent.click(tab("Graph"));
    fireEvent.change(await screen.findByLabelText("Show"), { target: { value: "load" } });
    await screen.findByText(/Used by 1 place/);

    fireEvent.click(tab("Code"));
    fireEvent.click(tab("Graph"));
    expect(await screen.findByLabelText("Show")).toHaveDisplayValue("load");
    await screen.findByText(/Used by 1 place/);

    for (const path of ["src/b.py", "src/a.py"]) {
      act(() => useUiStore.getState().openFile({ ...small, path }));
      fireEvent.click(tab("Graph"));
      expect(await screen.findByLabelText("Show")).toHaveDisplayValue("Whole file");
      expect(fileGraph).toHaveBeenLastCalledWith("A:/repo", path, null);
    }
  });
});
