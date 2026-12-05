import { act, fireEvent, render, screen, within } from "@testing-library/react";
import { QueryClientProvider } from "@tanstack/react-query";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { queryClient } from "@/lib/api/queryClient";
import { useProjectStore } from "@/stores/projectStore";
import { useRecentProjectsStore } from "@/stores/recentProjectsStore";
import { ProjectsPage } from "./ProjectsPage";

const project = {
  name: "repo",
  root_directory: "A:/repo",
  storage_directory: "A:/repo/.rip",
};

vi.mock("@/lib/api/endpoints", () => ({
  api: {
    openProject: vi.fn(async () => ({ root_directory: "A:/repo" })),
    projectInfo: vi.fn(async () => project),
  },
}));

vi.mock("sonner", () => ({
  toast: { success: vi.fn(), info: vi.fn() },
}));

const alpha = {
  name: "alpha",
  root_directory: "A:/alpha",
  storage_directory: "A:/alpha/.rip",
  created_at: "2026-01-01T00:00:00Z",
};
const beta = {
  name: "beta",
  root_directory: "A:/beta",
  storage_directory: "A:/beta/.rip",
  created_at: "2026-01-01T00:00:00Z",
};

function renderPage() {
  return render(
    <QueryClientProvider client={queryClient}>
      <ProjectsPage />
    </QueryClientProvider>,
  );
}

beforeEach(() => {
  queryClient.clear();
  useProjectStore.setState({ activeProject: null } as never);
  useRecentProjectsStore.setState({ projects: [] });
});

describe("ProjectsPage", () => {
  it("refreshes the index state after opening a project", async () => {
    const invalidate = vi.spyOn(queryClient, "invalidateQueries");

    useRecentProjectsStore.setState({
      projects: [{ ...alpha, opened_at: "2026-02-01T00:00:00.000Z" }],
    });
    renderPage();

    const input = screen.getByLabelText("Project root directory");

    await act(async () => {
      fireEvent.change(input, { target: { value: "A:/repo" } });
      fireEvent.submit(input.closest("form")!);
    });

    expect(invalidate).toHaveBeenCalledWith({
      queryKey: ["workspace", "index-status", "A:/repo"],
    });
    const rows = screen.getAllByRole("row").slice(1);
    expect(rows).toHaveLength(2);
    expect(within(rows[0]).getByText("repo")).toBeTruthy();
    expect(within(rows[1]).getByText("alpha")).toBeTruthy();
  });

  it("shows an empty state when there are no recent projects", () => {
    renderPage();

    expect(screen.getByText("No recent projects")).toBeTruthy();
  });

  it("removes a recent project from the table", () => {
    useRecentProjectsStore.setState({
      projects: [
        { ...alpha, opened_at: "2026-02-02T00:00:00.000Z" },
        { ...beta, opened_at: "2026-02-01T00:00:00.000Z" },
      ],
    });
    renderPage();

    expect(screen.getAllByRole("row")).toHaveLength(3);

    fireEvent.click(screen.getAllByRole("button", { name: /^Remove/ })[0]);

    const rows = screen.getAllByRole("row").slice(1);
    expect(rows).toHaveLength(1);
    expect(within(rows[0]).getByText("beta")).toBeTruthy();
  });

  it("keeps a recent project's name, path and time in one cell, so the path has the row's width", () => {
    useRecentProjectsStore.setState({
      projects: [{ ...alpha, opened_at: "2026-02-02T00:00:00.000Z" }],
    });
    renderPage();

    const cells = within(screen.getAllByRole("row")[1]).getAllByRole("cell");

    expect(cells).toHaveLength(3);
    expect(within(cells[0]).getByText("alpha")).toBeTruthy();
    expect(within(cells[0]).getByText("A:/alpha")).toHaveAttribute("title", "A:/alpha");
    expect(within(cells[0]).getByText(/^Opened /)).toBeTruthy();
  });

  it("opens a recent project as the active project", () => {
    useRecentProjectsStore.setState({
      projects: [
        { ...alpha, opened_at: "2026-02-02T00:00:00.000Z" },
        { ...beta, opened_at: "2026-02-01T00:00:00.000Z" },
      ],
    });
    renderPage();

    fireEvent.click(screen.getByRole("button", { name: "Open beta" }));

    expect(useProjectStore.getState().activeProject?.root_directory).toBe("A:/beta");
    expect(useRecentProjectsStore.getState().projects[0].root_directory).toBe("A:/beta");
  });
});
