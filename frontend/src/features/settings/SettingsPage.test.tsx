import { fireEvent, render, screen } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { useProjectStore } from "@/stores/projectStore";
import { useThemeStore } from "@/stores/themeStore";
import type { EvalRun } from "@/types/api";
import { SettingsPage } from "./SettingsPage";

let runs: EvalRun[] = [];

vi.mock("@/lib/api/endpoints", () => ({
  api: {
    systemStatus: vi.fn(async () => ({ active_provider: "ollama" })),
    activeModel: vi.fn(async () => ({
      active_model: "qwen3",
      active_provider: "ollama",
    })),
    effectiveModels: vi.fn(async () => ({ models: [] })),
    models: vi.fn(async () => ({ models: [{ name: "qwen3" }] })),
    modelConfiguration: vi.fn(async () => ({
      saved: false,
      path: "p",
      display_path: null,
      api_keys_present: {},
    })),
    evalRuns: vi.fn(async () => ({ runs, directory: ".eval-runs" })),
    mcpConnection: vi.fn(async () => ({
      python: "py",
      backend_directory: "b",
      root_directory: "A:/repo",
      claude_command: "claude mcp add rip -- py -m app.mcp",
      mcp_json: "{}",
    })),
  },
}));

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
});
