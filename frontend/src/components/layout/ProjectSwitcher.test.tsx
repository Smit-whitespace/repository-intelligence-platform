import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter } from "react-router";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { useProjectStore } from "@/stores/projectStore";
import { useRecentProjectsStore } from "@/stores/recentProjectsStore";
import { ProjectSwitcher } from "./ProjectSwitcher";

function info(name: string, root: string) {
  return {
    name,
    root_directory: root,
    storage_directory: `${root}/.rip`,
    created_at: "2026-01-01T00:00:00Z",
  };
}

const first = info("alpha", "A:/alpha");
const second = info("beta", "A:/beta");

vi.mock("@/lib/api/endpoints", () => ({
  api: {
    projectInfo: vi.fn(async (root: string) => {
      const { ApiError: Err } = await import("@/lib/api/errors");
      if (root === "A:/beta") throw new Err("not found", 404);
      return {
        name: "alpha",
        root_directory: root,
        storage_directory: `${root}/.rip`,
        created_at: "2026-01-01T00:00:00Z",
      };
    }),
  },
}));

beforeEach(() => {
  useProjectStore.setState({ activeProject: null } as never);
  useRecentProjectsStore.setState({
    projects: [
      { ...first, opened_at: "2026-02-02T00:00:00.000Z" },
      { ...second, opened_at: "2026-02-01T00:00:00.000Z" },
    ],
  });
});

function renderSwitcher() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter>
        <ProjectSwitcher />
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

describe("ProjectSwitcher", () => {
  it("is named for the action when no project is active", () => {
    renderSwitcher();
    expect(screen.getByRole("button", { name: "Open a project" })).toHaveAttribute(
      "aria-expanded",
      "false",
    );
  });

  it("disables a missing project and activates an available one", async () => {
    renderSwitcher();
    fireEvent.click(screen.getByRole("button", { name: "Open a project" }));

    const options = screen.getAllByRole("option");
    expect(options).toHaveLength(2);

    await waitFor(() => expect(options[1]).toHaveAttribute("aria-disabled", "true"));
    expect(within(options[1]).getByText("Missing")).toBeInTheDocument();

    fireEvent.click(options[1]);
    expect(useProjectStore.getState().activeProject).toBeNull();

    fireEvent.click(options[0]);
    expect(useProjectStore.getState().activeProject?.root_directory).toBe("A:/alpha");
    expect(screen.queryByRole("listbox")).not.toBeInTheDocument();
  });

  it("closes on Escape and on an outside click", () => {
    renderSwitcher();
    const button = screen.getByRole("button", { name: "Open a project" });

    fireEvent.click(button);
    expect(screen.getByRole("listbox")).toBeInTheDocument();
    fireEvent.keyDown(document, { key: "Escape" });
    expect(screen.queryByRole("listbox")).not.toBeInTheDocument();

    fireEvent.click(button);
    fireEvent.mouseDown(document.body);
    expect(screen.queryByRole("listbox")).not.toBeInTheDocument();
  });
});
