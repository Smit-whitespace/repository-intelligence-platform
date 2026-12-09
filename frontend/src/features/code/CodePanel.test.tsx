import { act, fireEvent, render, screen } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { api } from "@/lib/api/endpoints";
import { ApiError } from "@/lib/api/errors";
import { useUiStore, type CodeTarget } from "@/stores/uiStore";
import type { FileContent } from "@/types/api";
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
  api: { readFile: vi.fn() },
}));

const readFile = vi.mocked(api.readFile);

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
  view.fails = false;
  useUiStore.setState({ codePanel: null, codePanelMaximized: false, codePanelOpenCount: 0 });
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
