import { act, fireEvent, render, screen } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { StrictMode } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { useChatStore } from "@/stores/chatStore";
import { useProjectStore } from "@/stores/projectStore";
import { useUiStore } from "@/stores/uiStore";
import { ChatPage } from "./ChatPage";

type Options = {
  onMessage: (message: string) => void;
  onEvent?: (event: string, data: string) => void;
  onError?: (error: Error) => void;
  onDone?: () => void;
};

const mocks = vi.hoisted(() => ({ options: null as Options | null }));

vi.mock("@/lib/sse/sseClient", () => ({
  createSseClient: (_path: string, options: Options) => {
    mocks.options = options;
    return { close: vi.fn() };
  },
}));

vi.mock("@/lib/api/queries", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/api/queries")>()),
  useActiveModel: () => ({ data: { active_model: "m" }, isError: false }),
}));

const NOTE = "Updated 2 of 5 files; the rest will update on the next question.";

const partial = JSON.stringify({
  state: "partial",
  changed_files: 5,
  added_files: 0,
  removed_files: 0,
  updated_files: 2,
  pending_files: 3,
  seconds: 20,
  note: NOTE,
});

function renderPage(client = new QueryClient()) {
  render(
    <QueryClientProvider client={client}>
      <ChatPage />
    </QueryClientProvider>,
  );

  return client;
}

const updated = JSON.stringify({
  state: "updated",
  changed_files: 1,
  added_files: 0,
  removed_files: 0,
  updated_files: 1,
  pending_files: 0,
  seconds: 1,
  note: null,
});

async function ask() {
  const box = screen.getByLabelText("Chat query");
  await act(async () => {
    fireEvent.change(box, { target: { value: "hello" } });
    fireEvent.submit(box.closest("form")!);
  });
}

beforeEach(() => {
  Element.prototype.scrollTo = vi.fn();
  mocks.options = null;
  useChatStore.setState({ messages: [], isStreaming: false });
  useProjectStore.setState({
    activeProject: { name: "p", root_directory: "A:/repo" },
  } as never);
});

describe("ChatPage index updates", () => {
  it("shows the update progress, then the note for a partial update", async () => {
    renderPage();
    await ask();

    act(() => mocks.options!.onEvent!("index-progress", '{"files":3}'));
    expect(screen.getByText("Updating index (3 files)…")).toBeInTheDocument();

    act(() => mocks.options!.onEvent!("index", partial));
    expect(screen.queryByText(/Updating index/)).not.toBeInTheDocument();
    expect(screen.getByText(NOTE)).toBeInTheDocument();

    act(() => mocks.options!.onMessage("The answer"));
    expect(screen.getByText("The answer")).toBeInTheDocument();
    expect(screen.getByText(NOTE)).toBeInTheDocument();
  });

  it("says 1 file, not 1 files", async () => {
    renderPage();
    await ask();

    act(() => mocks.options!.onEvent!("index-progress", '{"files":1}'));

    expect(screen.getByText("Updating index (1 file)…")).toBeInTheDocument();
  });

  it("hides the progress line when the answer starts", async () => {
    renderPage();
    await ask();

    act(() => mocks.options!.onEvent!("index-progress", '{"files":1}'));
    act(() => mocks.options!.onMessage("Answer"));

    expect(screen.queryByText(/Updating index/)).not.toBeInTheDocument();
  });

  it("shows nothing for an update that finished", async () => {
    renderPage();
    await ask();

    act(() => mocks.options!.onEvent!("index-progress", '{"files":1}'));
    act(() => mocks.options!.onEvent!("index", updated));

    expect(screen.queryByText(/Updating index/)).not.toBeInTheDocument();
    expect(screen.queryByText(/files/)).not.toBeInTheDocument();
  });

  it("shows the detail of an error event", async () => {
    renderPage();
    await ask();

    act(() =>
      mocks.options!.onEvent!(
        "error",
        JSON.stringify({ status: 502, detail: "Ollama is not reachable." }),
      ),
    );

    expect(screen.getByText("Ollama is not reachable.")).toBeInTheDocument();
    expect(useChatStore.getState().isStreaming).toBe(false);
  });

  it("does not count named events as answer content", async () => {
    renderPage();
    await ask();

    act(() => mocks.options!.onEvent!("index-progress", '{"files":1}'));
    act(() => mocks.options!.onError!(new Error("boom")));

    expect(
      screen.getByText("Chat stream failed before a response was received."),
    ).toBeInTheDocument();
  });

  it("refreshes the index state after a stream that updated the index", async () => {
    const client = renderPage();
    const invalidate = vi.spyOn(client, "invalidateQueries");
    await ask();

    act(() => mocks.options!.onEvent!("index", updated));
    act(() => mocks.options!.onMessage("Answer"));
    expect(invalidate).not.toHaveBeenCalled();

    act(() => mocks.options!.onDone!());

    expect(invalidate).toHaveBeenCalledWith({
      queryKey: ["workspace", "index-status", "A:/repo"],
    });
  });

  it("leaves the index state alone when the stream sent no index event", async () => {
    const client = renderPage();
    const invalidate = vi.spyOn(client, "invalidateQueries");
    await ask();

    act(() => mocks.options!.onMessage("Answer"));
    act(() => mocks.options!.onDone!());

    expect(invalidate).not.toHaveBeenCalled();
  });
});

describe("ChatPage layout", () => {
  it("renders answers as documents, not bubbles", async () => {
    const { container } = render(
      <QueryClientProvider client={new QueryClient()}>
        <ChatPage />
      </QueryClientProvider>,
    );
    await ask();
    await act(async () => {
      mocks.options?.onMessage("An answer.");
    });

    const question = container.querySelector('[data-message-role="question"]');
    const answer = container.querySelector('[data-message-role="answer"]');

    expect(question).not.toBeNull();
    expect(answer).not.toBeNull();
    expect(answer).toHaveClass("font-prose");
    for (const element of [question, answer]) {
      expect(element?.className).not.toContain("bg-");
      expect(element?.className).not.toContain("rounded");
    }
  });
});

describe("ChatPage citations", () => {
  const SERVICE = "backend/app/chat/service.py";
  const payload = (over: Record<string, unknown> = {}) =>
    JSON.stringify({
      claims: [
        { text: "`run` starts it [E1].", status: "cited", reason: null, labels: ["E1"] },
        { text: "`stop` ends it.", status: "unverified", reason: "missing", labels: [] },
        { text: "`kill` is fast [E1].", status: "cited", reason: null, labels: ["E1"] },
      ],
      excerpts: { E1: { path: SERVICE, start_line: 49, end_line: 60, status: "valid" } },
      shown: [{ path: "other.py", start_line: 1, end_line: 20 }],
      ...over,
    });
  const ANSWER = "`run` starts it [E1]. `stop` ends it. `kill` is fast [E1].";

  beforeEach(() => {
    useUiStore.setState({ codePanel: null });
  });

  it("adds buttons, the marker and the summary when the citations event arrives", async () => {
    renderPage();
    await ask();
    act(() => mocks.options!.onMessage(ANSWER));
    act(() => mocks.options!.onEvent!("citations", payload()));
    act(() => mocks.options!.onDone!());

    expect(screen.getAllByRole("button", { name: /^Open backend\/app\/chat\/service\.py/ })).toHaveLength(2);
    expect(screen.getByText("unverified")).toBeInTheDocument();
    expect(screen.getByText("2 of 3 claims cite code")).toBeInTheDocument();
    expect(screen.queryByText(/could not be checked/)).toBeNull();
    expect(screen.queryByText(/did not finish/)).toBeNull();
  });

  it("opens the cited lines in the code panel", async () => {
    renderPage();
    await ask();
    act(() => mocks.options!.onMessage(ANSWER));
    act(() => mocks.options!.onEvent!("citations", payload()));

    fireEvent.click(screen.getAllByRole("button", { name: /lines 49 to 60/ })[0]);

    expect(useUiStore.getState().codePanel).toEqual({
      rootDirectory: "A:/repo",
      path: SERVICE,
      line: 49,
      endLine: 60,
    });
  });

  it("opens a one-line excerpt at that line with no range", async () => {
    renderPage();
    await ask();
    act(() => mocks.options!.onMessage(ANSWER));
    act(() =>
      mocks.options!.onEvent!(
        "citations",
        payload({
          excerpts: { E1: { path: SERVICE, start_line: 49, end_line: 49, status: "valid" } },
        }),
      ),
    );

    fireEvent.click(screen.getAllByRole("button", { name: /line 49$/ })[0]);

    expect(useUiStore.getState().codePanel).toEqual({
      rootDirectory: "A:/repo",
      path: SERVICE,
      line: 49,
      endLine: null,
    });
  });

  it("shows no summary for an answer with no claims", async () => {
    renderPage();
    await ask();
    act(() => mocks.options!.onMessage("Plain words."));
    act(() => mocks.options!.onEvent!("citations", payload({ claims: [], excerpts: {} })));

    expect(screen.queryByText(/claims cite code/)).toBeNull();
    expect(screen.queryByText("Code the model was shown")).toBeNull();
  });

  it("says a stopped answer did not finish", async () => {
    renderPage();
    await ask();
    act(() => mocks.options!.onMessage("Half an answ"));
    expect(screen.queryByText(/did not finish/)).toBeNull();

    fireEvent.click(screen.getByRole("button", { name: "Stop generating" }));

    expect(
      screen.getByText("This answer did not finish, so its citations were not checked."),
    ).toBeInTheDocument();
  });

  it("ends the answer when the page is left in the middle of it", async () => {
    const client = new QueryClient();
    const first = render(
      <QueryClientProvider client={client}>
        <ChatPage />
      </QueryClientProvider>,
    );
    await ask();
    act(() => mocks.options!.onMessage("Half an answ"));
    expect(screen.getByText("Generating response")).toBeInTheDocument();

    first.unmount();
    renderPage(client);

    expect(screen.queryByText("Generating response")).toBeNull();
    expect(screen.getByLabelText("Chat query")).toBeEnabled();
    expect(
      screen.getByText("This answer did not finish, so its citations were not checked."),
    ).toBeInTheDocument();
  });

  it("keeps streaming under StrictMode, whose extra cleanup runs before any stream exists", async () => {
    render(
      <StrictMode>
        <QueryClientProvider client={new QueryClient()}>
          <ChatPage />
        </QueryClientProvider>
      </StrictMode>,
    );
    await ask();
    act(() => mocks.options!.onMessage("Half an answ"));

    expect(screen.getByText("Generating response")).toBeInTheDocument();
  });

  it("leaves a finished answer alone when the page is left", async () => {
    const first = render(
      <QueryClientProvider client={new QueryClient()}>
        <ChatPage />
      </QueryClientProvider>,
    );
    await ask();
    act(() => mocks.options!.onMessage("A whole answer."));
    act(() => mocks.options!.onDone!());

    first.unmount();

    expect(useChatStore.getState().isStreaming).toBe(false);
  });

  it("says an answer that finished without a check could not be checked", async () => {
    renderPage();
    await ask();
    act(() => mocks.options!.onMessage("A whole answer."));
    act(() => mocks.options!.onDone!());

    expect(
      screen.getByText("The citations of this answer could not be checked."),
    ).toBeInTheDocument();
    expect(screen.queryByText(/did not finish/)).toBeNull();
  });

  it("copies the answer with paths instead of labels", async () => {
    const writeText = vi.fn().mockResolvedValue(undefined);
    Object.defineProperty(navigator, "clipboard", { value: { writeText }, configurable: true });
    renderPage();
    await ask();
    act(() => mocks.options!.onMessage(ANSWER));
    act(() => mocks.options!.onEvent!("citations", payload()));

    const copies = screen.getAllByRole("button", { name: "Copy message" });
    fireEvent.click(copies[copies.length - 1]);

    expect(writeText).toHaveBeenCalledWith(
      `\`run\` starts it (${SERVICE}:49-60). \`stop\` ends it. \`kill\` is fast (${SERVICE}:49-60).`,
    );
  });

  it("lists what the model was shown only when fewer than half the claims are cited", async () => {
    // 1 of 2 is exactly half: no list.
    const claims = (cited: number, total: number) =>
      Array.from({ length: total }, (_, index) => ({
        text: `\`c${index}\` runs.`,
        status: index < cited ? "cited" : "unverified",
        reason: index < cited ? null : "missing",
        labels: [],
      }));
    renderPage();
    await ask();
    act(() => mocks.options!.onMessage("`c0` runs. `c1` runs."));
    act(() => mocks.options!.onEvent!("citations", payload({ claims: claims(1, 2) })));
    expect(screen.queryByText("Code the model was shown")).toBeNull();

    // 1 of 3 is fewer than half: list, and each entry opens its lines.
    act(() => mocks.options!.onEvent!("citations", payload({ claims: claims(1, 3) })));
    expect(screen.getByText("Code the model was shown")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Open other.py, lines 1 to 20" }));
    expect(useUiStore.getState().codePanel).toMatchObject({ path: "other.py", line: 1, endLine: 20 });
  });

  it("opens each answer's own file when two answers both cite [E1]", async () => {
    const one = payload();
    const two = payload({
      excerpts: { E1: { path: "second.py", start_line: 3, end_line: 3, status: "valid" } },
    });
    renderPage();
    await ask();
    act(() => mocks.options!.onMessage(ANSWER));
    act(() => mocks.options!.onEvent!("citations", one));
    act(() => mocks.options!.onDone!());
    await ask();
    act(() => mocks.options!.onMessage(ANSWER));
    act(() => mocks.options!.onEvent!("citations", two));

    fireEvent.click(screen.getAllByRole("button", { name: /Open second\.py/ })[0]);
    expect(useUiStore.getState().codePanel?.path).toBe("second.py");
    fireEvent.click(screen.getAllByRole("button", { name: /Open backend\/app\/chat\/service\.py/ })[0]);
    expect(useUiStore.getState().codePanel?.path).toBe(SERVICE);
  });

  it("opens files in the project the answer was asked in, not the active one", async () => {
    renderPage();
    await ask();
    act(() => mocks.options!.onMessage(ANSWER));
    act(() => mocks.options!.onEvent!("citations", payload()));

    act(() =>
      useProjectStore.setState({
        activeProject: { name: "q", root_directory: "A:/other" },
      } as never),
    );
    fireEvent.click(screen.getAllByRole("button", { name: /lines 49 to 60/ })[0]);

    expect(useUiStore.getState().codePanel?.rootDirectory).toBe("A:/repo");
  });
});
