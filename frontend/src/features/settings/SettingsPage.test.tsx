import { fireEvent, render, screen, within } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { ApiError } from "@/lib/api/errors";
import { useProjectStore } from "@/stores/projectStore";
import { useThemeStore } from "@/stores/themeStore";
import type { EvalRun } from "@/types/api";
import { SettingsPage } from "./SettingsPage";

let runs: EvalRun[] = [];

const { api } = vi.hoisted(() => ({
  api: {
    systemStatus: vi.fn(),
    activeModel: vi.fn(),
    effectiveModels: vi.fn(),
    models: vi.fn(),
    modelConfiguration: vi.fn(),
    evalRuns: vi.fn(),
    mcpConnection: vi.fn(),
  },
}));

vi.mock("@/lib/api/endpoints", () => ({ api }));

function renderPage() {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  render(
    <QueryClientProvider client={client}>
      <SettingsPage />
    </QueryClientProvider>,
  );
}

beforeEach(() => {
  runs = [];
  api.systemStatus.mockResolvedValue({ active_provider: "ollama" });
  api.activeModel.mockResolvedValue({ active_model: "qwen3", active_provider: "ollama" });
  api.effectiveModels.mockResolvedValue({ models: [] });
  api.models.mockResolvedValue({ models: [{ name: "qwen3" }] });
  api.modelConfiguration.mockResolvedValue({
    saved: false,
    path: "p",
    display_path: null,
    api_keys_present: {},
  });
  api.evalRuns.mockImplementation(async () => ({ runs, directory: ".eval-runs" }));
  api.mcpConnection.mockResolvedValue({
    python: "py",
    backend_directory: "b",
    root_directory: "A:/repo",
    claude_command: "claude mcp add rip -- py -m app.mcp",
    mcp_json: "{}",
  });
  useProjectStore.setState({ activeProject: null } as never);
  useThemeStore.setState({ theme: "system" });
});

describe("SettingsPage", () => {
  it("chooses a theme from the radio group", async () => {
    renderPage();
    fireEvent.click(await screen.findByRole("radio", { name: /Paper/ }));
    expect(useThemeStore.getState().theme).toBe("paper");
  });

  it("shows eval metrics as percentages and MRR to two decimals", async () => {
    runs = [
      {
        kind: "retrieval",
        finished_at: "2026-12-01T10:00:00Z",
        set: "core",
        model: "qwen3",
        summary: { hit_at_1: 0.7, mrr: 0.512, unknown_key: 5 },
        file: "r.json",
      },
    ];
    renderPage();
    expect(await screen.findByText("70%")).toBeInTheDocument();
    expect(screen.getByText("0.51")).toBeInTheDocument();
    expect(screen.queryByText(/unknown/i)).not.toBeInTheDocument();
  });

  it("shows how many claims are cited and the median claims per answer", async () => {
    runs = [
      {
        kind: "answers",
        finished_at: "2026-12-01T10:00:00Z",
        set: "tuning",
        model: "qwen3",
        summary: { cited_claims: 0.62, claims_per_answer: 9.5, claims_per_answer_median: 3 },
        file: "a.json",
      },
    ];
    renderPage();
    expect(await screen.findByText("Claims cited")).toBeInTheDocument();
    expect(screen.getByText("62%")).toBeInTheDocument();
    expect(screen.getByText("Claims per answer")).toBeInTheDocument();
    expect(screen.getByText("3.00")).toBeInTheDocument();
    expect(screen.queryByText("9.50")).not.toBeInTheDocument();
  });

  it("shows the mean claims per answer when the run has no median", async () => {
    runs = [
      {
        kind: "answers",
        finished_at: "2026-12-01T10:00:00Z",
        set: "tuning",
        model: "qwen3",
        summary: { claims_per_answer: 9.5 },
        file: "a.json",
      },
    ];
    renderPage();
    expect(await screen.findByText("9.50")).toBeInTheDocument();
  });

  it("shows how often the cited code supports its claim", async () => {
    runs = [
      {
        kind: "citations",
        finished_at: "2026-12-03T10:00:00Z",
        set: "support sample",
        model: "qwen3",
        summary: { unsupported: 0.24, labelled: 50, owner_checked: 15, owner_disagreed: 2 },
        file: "citations-1.json",
      },
    ];
    renderPage();
    expect(await screen.findByText("Citations")).toBeInTheDocument();
    expect(screen.getByText("Not supported by the cited code")).toBeInTheDocument();
    expect(screen.getByText("24%")).toBeInTheDocument();
    expect(screen.getByText("Labelled by Claude")).toBeInTheDocument();
    expect(screen.getByText("50")).toBeInTheDocument();
    expect(screen.getByText("Checked by a person")).toBeInTheDocument();
    expect(screen.getByText("15")).toBeInTheDocument();
    expect(screen.getByText("Disagreed")).toBeInTheDocument();
    expect(screen.getByText("2")).toBeInTheDocument();
  });

  it("explains how to create eval runs when there are none", async () => {
    renderPage();
    expect(await screen.findByText(/No eval runs yet/)).toBeInTheDocument();
  });

  it("shows the MCP command for the active project", async () => {
    useProjectStore.setState({
      activeProject: {
        name: "repo",
        root_directory: "A:/repo",
        storage_directory: "A:/repo/.rip",
      },
    } as never);
    renderPage();
    expect(
      await screen.findByText("claude mcp add rip -- py -m app.mcp"),
    ).toBeInTheDocument();
    expect(screen.getByText("Connect an agent to repo")).toBeInTheDocument();
  });

  it("asks to open a project when none is active", async () => {
    renderPage();
    expect(
      await screen.findByText("Open a project to get its connection commands"),
    ).toBeInTheDocument();
    expect(document.body.textContent).not.toMatch(/coming soon/i);
  });

  it("shows failed model and accuracy requests as request errors, like MCP", async () => {
    api.models.mockRejectedValue(new ApiError("models broke", 500));
    api.effectiveModels.mockRejectedValue(new ApiError("effective broke", 500));
    api.evalRuns.mockRejectedValue(new ApiError("eval runs broke", 500));
    renderPage();

    const failures = await screen.findAllByRole("heading", { name: "Request failed" });
    expect(failures).toHaveLength(3);
    for (const message of ["models broke", "effective broke", "eval runs broke"]) {
      const failure = failures.find((heading) =>
        heading.parentElement?.textContent?.includes(message),
      );
      expect(failure, message).toBeDefined();
      expect(within(failure?.parentElement as HTMLElement).getByText(message)).toBeInTheDocument();
    }
  });
});
