import { render, screen } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter } from "react-router";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { useAuthStore } from "@/stores/authStore";
import { useProjectStore } from "@/stores/projectStore";
import { TopBar } from "./TopBar";

const { api } = vi.hoisted(() => ({
  api: {
    health: vi.fn(async () => ({ status: "healthy" })),
    systemStatus: vi.fn(async () => ({ active_provider: "ollama", active_model: "m1" })),
    projectInfo: vi.fn(),
  },
}));

vi.mock("@/lib/api/endpoints", () => ({ api }));

function renderTopBar() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={client}>
      <MemoryRouter>
        <TopBar />
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

beforeEach(() => {
  useProjectStore.setState({ activeProject: null });
});

describe("TopBar", () => {
  it("has no project switcher until signed in, so nothing asks for projects without a token", async () => {
    useAuthStore.setState({ token: null, rejected: false });
    renderTopBar();

    expect(await screen.findByText("Backend connected · not signed in")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Open a project" })).not.toBeInTheDocument();
  });

  it("has no project switcher when the saved token was refused", () => {
    useAuthStore.setState({ token: "old", rejected: true });
    renderTopBar();

    expect(screen.queryByRole("button", { name: "Open a project" })).not.toBeInTheDocument();
  });

  it("shows the project switcher once signed in", () => {
    useAuthStore.setState({ token: "token", rejected: false });
    renderTopBar();

    expect(screen.getByRole("button", { name: "Open a project" })).toBeInTheDocument();
  });
});
