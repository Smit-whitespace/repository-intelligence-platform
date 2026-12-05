import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter } from "react-router";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { ApiError } from "@/lib/api/errors";
import { queryKeys } from "@/lib/api/queries";
import { queryClient } from "@/lib/api/queryClient";
import { useProjectStore } from "@/stores/projectStore";
import { useRecentProjectsStore } from "@/stores/recentProjectsStore";
import { useUiStore } from "@/stores/uiStore";
import { DashboardPage } from "./DashboardPage";

const { api } = vi.hoisted(() => ({
  api: {
    health: vi.fn(),
    systemStatus: vi.fn(),
    systemVersion: vi.fn(),
    activeModel: vi.fn(),
    models: vi.fn(),
    indexStatus: vi.fn(),
    projectInfo: vi.fn(),
    repositoryIndex: vi.fn(),
  },
}));

vi.mock("@/lib/api/endpoints", () => ({ api }));

function info(name: string) {
  return {
    name,
    root_directory: `A:/${name}`,
    storage_directory: `A:/${name}/.rip`,
    created_at: "2026-01-01T00:00:00Z",
  };
}
const alpha = info("alpha");
const beta = info("beta");
const gone = info("gone");

function file(path: string, size: number) {
  return {
    name: path,
    relative_path: path,
    is_directory: false,
    size_bytes: size,
    modified_at: "2026-02-01T00:00:00Z",
    language: "python",
    sha256: null,
    is_text_file: true,
    mime_type: null,
  };
}

/** The value beside a label in the facts list. */
function fact(label: string): string | null | undefined {
  return screen.getByText(label, { selector: "dt" }).nextElementSibling?.textContent;
}

function renderPage() {
  return render(
    <QueryClientProvider client={queryClient}>
      <MemoryRouter>
        <DashboardPage />
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

beforeEach(() => {
  queryClient.clear();
  vi.clearAllMocks();
  api.health.mockResolvedValue({ status: "ok" });
  api.systemStatus.mockResolvedValue({
    provider_connectivity: "connected",
    active_model: "m1",
    repository_status: "not_loaded",
    indexing_state: "unknown",
  });
  api.systemVersion.mockResolvedValue({ application_version: "1.2.3" });
  api.activeModel.mockResolvedValue({ active_model: "m1" });
  api.models.mockResolvedValue({
    models: [
      { provider: "ollama", name: "m1" },
      { provider: "ollama", name: "embed" },
    ],
  });
  api.indexStatus.mockResolvedValue({
    state: "up_to_date",
    changed_files: 0,
    added_files: 0,
    removed_files: 0,
    updated_files: 0,
    pending_files: 0,
    seconds: 0,
    note: null,
  });
  api.projectInfo.mockImplementation(async (root: string) => {
    if (root === gone.root_directory) throw new ApiError("not found", 404);
    return info(root.replace("A:/", ""));
  });
  api.repositoryIndex.mockImplementation(async (root: string) => ({
    summary: { files: 2, directories: 0, total_size_bytes: 300 },
    entries: [file(`${root}-big.py`, 200), file("small.py", 100)],
  }));
  useProjectStore.setState({ activeProject: alpha } as never);
  useUiStore.setState({ codePanel: null });
  useRecentProjectsStore.setState({
    projects: [
      { ...alpha, opened_at: "2026-02-03T00:00:00.000Z" },
      { ...beta, opened_at: "2026-02-02T00:00:00.000Z" },
      { ...gone, opened_at: "2026-02-01T00:00:00.000Z" },
    ],
  });
});

describe("DashboardPage", () => {
  it("shows statistics for the active project by default", async () => {
    renderPage();
    expect(await screen.findAllByText("A:/alpha-big.py")).not.toHaveLength(0);
    expect(api.repositoryIndex).toHaveBeenCalledWith("A:/alpha");
  });

  it("filters to another project without changing the active project", async () => {
    renderPage();
    await screen.findAllByText("A:/alpha-big.py");

    fireEvent.change(screen.getByLabelText("Project"), {
      target: { value: "A:/beta" },
    });

    expect(await screen.findAllByText("A:/beta-big.py")).not.toHaveLength(0);
    expect(api.repositoryIndex).toHaveBeenCalledWith("A:/beta");
    expect(useProjectStore.getState().activeProject?.root_directory).toBe("A:/alpha");
  });

  it("lists the active project even when it is not in recents", async () => {
    useRecentProjectsStore.setState({ projects: [] });
    renderPage();
    expect(await screen.findAllByText("A:/alpha-big.py")).not.toHaveLength(0);
    expect(screen.getByRole("option", { name: "alpha" })).toBeTruthy();
  });

  it("explains a missing folder and never scans it", async () => {
    renderPage();
    await screen.findAllByText("A:/alpha-big.py");
    await screen.findByRole("option", { name: "gone (missing)" });

    fireEvent.change(screen.getByLabelText("Project"), {
      target: { value: "A:/gone" },
    });

    expect(await screen.findByText("This folder no longer exists")).toBeTruthy();
    const scanned = (mock: { mock: { calls: unknown[][] } }) =>
      mock.mock.calls.some(([root]) => root === "A:/gone");
    expect(scanned(api.repositoryIndex)).toBe(false);
    expect(scanned(api.indexStatus)).toBe(false);

    fireEvent.click(screen.getByRole("button", { name: "Remove from recent" }));
    expect(
      useRecentProjectsStore.getState().projects.some((p) => p.name === "gone"),
    ).toBe(false);
    expect(useProjectStore.getState().activeProject?.root_directory).toBe("A:/alpha");
  });

  it("removes and closes the active project when its folder is gone", async () => {
    useProjectStore.setState({ activeProject: gone } as never);
    renderPage();

    expect(await screen.findByText("This folder no longer exists")).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Remove from recent" })).not.toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Open projects" }).getAttribute("href")).toBe(
      "/projects",
    );

    fireEvent.click(screen.getByRole("button", { name: "Remove and close" }));

    expect(useProjectStore.getState().activeProject).toBeNull();
    expect(
      useRecentProjectsStore.getState().projects.some((p) => p.name === "gone"),
    ).toBe(false);
    // The screen moves on to the next recent project.
    expect(await screen.findAllByText("A:/alpha-big.py")).not.toHaveLength(0);
  });

  it("invites opening a project once the gone active project was the last one", async () => {
    useProjectStore.setState({ activeProject: gone } as never);
    useRecentProjectsStore.setState({
      projects: [{ ...gone, opened_at: "2026-02-01T00:00:00.000Z" }],
    });
    renderPage();

    fireEvent.click(await screen.findByRole("button", { name: "Remove and close" }));

    expect(await screen.findByText("Open a project to see its statistics")).toBeTruthy();
  });

  it("shows an error with retry when the project check fails, and does not scan", async () => {
    api.projectInfo.mockImplementation(async (root: string) => {
      if (root === beta.root_directory) throw new ApiError("backend broke", 500);
      return info(root.replace("A:/", ""));
    });
    renderPage();
    await screen.findAllByText("A:/alpha-big.py");

    fireEvent.change(screen.getByLabelText("Project"), {
      target: { value: "A:/beta" },
    });

    expect(await screen.findByText("backend broke")).toBeTruthy();
    expect(api.repositoryIndex.mock.calls.some(([r]) => r === "A:/beta")).toBe(false);

    api.projectInfo.mockImplementation(async (root: string) => info(root.replace("A:/", "")));
    fireEvent.click(screen.getByRole("button", { name: "Retry" }));

    expect(await screen.findAllByText("A:/beta-big.py")).not.toHaveLength(0);
  });

  it("shows loading while the project check is pending", async () => {
    api.projectInfo.mockImplementation(() => new Promise(() => {}));
    renderPage();
    expect(await screen.findByText("Checking project")).toBeTruthy();
  });

  it("rescans with refresh", async () => {
    renderPage();
    await screen.findAllByText("A:/alpha-big.py");

    fireEvent.click(screen.getByRole("button", { name: "Rescan" }));

    await waitFor(() =>
      expect(api.repositoryIndex).toHaveBeenCalledWith("A:/alpha", { refresh: true }),
    );
  });

  it("keeps a rescan's result with the project it scanned when the filter moves on", async () => {
    let finishRescan: (index: unknown) => void = () => {};
    const scan = api.repositoryIndex.getMockImplementation();
    api.repositoryIndex.mockImplementation((root: string, options?: { refresh?: boolean }) =>
      options?.refresh
        ? new Promise((resolve) => {
            finishRescan = resolve;
          })
        : scan?.(root),
    );
    renderPage();
    await screen.findAllByText("A:/alpha-big.py");

    fireEvent.click(screen.getByRole("button", { name: "Rescan" }));
    await waitFor(() =>
      expect(api.repositoryIndex).toHaveBeenCalledWith("A:/alpha", { refresh: true }),
    );
    fireEvent.change(screen.getByLabelText("Project"), {
      target: { value: "A:/beta" },
    });
    await screen.findAllByText("A:/beta-big.py");

    await act(async () => {
      finishRescan({
        summary: { files: 1, directories: 0, total_size_bytes: 500 },
        entries: [file("A:/alpha-rescanned.py", 500)],
      });
    });

    // The rescan has settled once nothing shows it as running.
    await waitFor(() =>
      expect(screen.queryByText("Scanning repository")).not.toBeInTheDocument(),
    );
    expect(screen.queryAllByText("A:/alpha-rescanned.py")).toHaveLength(0);
    expect(screen.getAllByText("A:/beta-big.py")).not.toHaveLength(0);
    expect(queryClient.getQueryData(queryKeys.repositoryIndex("A:/beta"))).toMatchObject({
      entries: [{ relative_path: "A:/beta-big.py" }, { relative_path: "small.py" }],
    });
    expect(queryClient.getQueryData(queryKeys.repositoryIndex("A:/alpha"))).toMatchObject({
      entries: [{ relative_path: "A:/alpha-rescanned.py" }],
    });
  });

  it("still shows a running rescan after the filter moves away and back", async () => {
    const scan = api.repositoryIndex.getMockImplementation();
    api.repositoryIndex.mockImplementation((root: string, options?: { refresh?: boolean }) =>
      options?.refresh ? new Promise(() => {}) : scan?.(root),
    );
    renderPage();
    await screen.findAllByText("A:/alpha-big.py");
    fireEvent.click(screen.getByRole("button", { name: "Rescan" }));
    await waitFor(() =>
      expect(api.repositoryIndex).toHaveBeenCalledWith("A:/alpha", { refresh: true }),
    );

    fireEvent.change(screen.getByLabelText("Project"), { target: { value: "A:/beta" } });
    await screen.findAllByText("A:/beta-big.py");
    expect(screen.getByRole("button", { name: "Rescan" })).toBeEnabled();

    fireEvent.change(screen.getByLabelText("Project"), { target: { value: "A:/alpha" } });
    await screen.findAllByText("A:/alpha-big.py");

    expect(screen.getByRole("button", { name: "Rescan" })).toBeDisabled();
    expect(screen.getByText("Scanning repository")).toBeInTheDocument();
  });

  it("opens a largest file in the code panel", async () => {
    renderPage();
    const buttons = await screen.findAllByRole("button", { name: "A:/alpha-big.py" });

    fireEvent.click(buttons[0]);

    expect(useUiStore.getState().codePanel).toEqual({
      rootDirectory: "A:/alpha",
      path: "A:/alpha-big.py",
      line: null,
    });
  });

  it("opens files under the selected project, not the active one", async () => {
    renderPage();
    await screen.findAllByText("A:/alpha-big.py");
    fireEvent.change(screen.getByLabelText("Project"), {
      target: { value: "A:/beta" },
    });
    const buttons = await screen.findAllByRole("button", { name: "A:/beta-big.py" });

    fireEvent.click(buttons[0]);

    expect(useUiStore.getState().codePanel).toEqual({
      rootDirectory: "A:/beta",
      path: "A:/beta-big.py",
      line: null,
    });
  });

  it("invites opening a project when there is none", async () => {
    useProjectStore.setState({ activeProject: null } as never);
    useRecentProjectsStore.setState({ projects: [] });
    renderPage();
    expect(await screen.findByText("Open a project to see its statistics")).toBeTruthy();
    expect(screen.getByRole("link", { name: "Open projects" }).getAttribute("href")).toBe(
      "/projects",
    );
  });

  it("shows the workspace facts with no project open", async () => {
    useProjectStore.setState({ activeProject: null } as never);
    useRecentProjectsStore.setState({ projects: [] });
    renderPage();

    await screen.findByText("Open a project to see its statistics");
    expect(fact("Backend")).toBe("ok");
    expect(fact("Provider")).toBe("connected");
    expect(fact("Version")).toBe("1.2.3");
    await waitFor(() => expect(fact("Active model")).toBe("m1"));
    await waitFor(() => expect(fact("Installed models")).toBe("m1, embed"));
    expect(screen.queryByText("Root", { selector: "dt" })).not.toBeInTheDocument();
  });

  it("shows the selected project's root, and keeps the facts while its folder is missing", async () => {
    renderPage();
    await screen.findAllByText("A:/alpha-big.py");
    expect(fact("Root")).toBe("A:/alpha");

    fireEvent.change(screen.getByLabelText("Project"), {
      target: { value: "A:/gone" },
    });

    expect(await screen.findByText("This folder no longer exists")).toBeTruthy();
    expect(fact("Root")).toBe("A:/gone");
    expect(fact("Backend")).toBe("ok");
    expect(fact("Version")).toBe("1.2.3");
  });

  it("keeps the facts while the project is checked", async () => {
    api.projectInfo.mockImplementation(() => new Promise(() => {}));
    renderPage();

    expect(await screen.findByText("Checking project")).toBeTruthy();
    expect(fact("Backend")).toBe("ok");
    expect(fact("Root")).toBe("A:/alpha");
  });

  it("tells projects with the same name apart in the filter", async () => {
    const clone = { ...info("alpha"), root_directory: "B:/clones/alpha" };
    useRecentProjectsStore.setState({
      projects: [
        { ...alpha, opened_at: "2026-02-03T00:00:00.000Z" },
        { ...clone, opened_at: "2026-02-02T00:00:00.000Z" },
        { ...beta, opened_at: "2026-02-01T00:00:00.000Z" },
      ],
    });
    renderPage();
    await screen.findAllByText("A:/alpha-big.py");

    expect(screen.getByRole("option", { name: "alpha — A:/alpha" })).toHaveAttribute(
      "title",
      "A:/alpha",
    );
    expect(screen.getByRole("option", { name: "alpha — B:/clones/alpha" })).toBeTruthy();
    expect(screen.getByRole("option", { name: "beta" })).toHaveAttribute("title", "A:/beta");
  });
});
