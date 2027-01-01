import { QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { queryClient } from "@/lib/api/queryClient";
import { useProjectStore } from "@/stores/projectStore";
import { useUiStore } from "@/stores/uiStore";
import { EditingPage } from "./EditingPage";

const proposal = {
  proposal_id: "p1",
  created_at: "2026-01-01T00:00:00Z",
  updated_at: "2026-01-01T00:00:00Z",
  status: "pending",
  source: "agent",
  description: "Tidy things",
  model: null,
  notes: null,
  files: [
    {
      path: "src/old.py",
      change: "modify",
      added_lines: 1,
      removed_lines: 0,
      diff: "--- a/src/old.py\n+++ b/src/old.py\n@@ -10,3 +12,4 @@\n+x\n",
    },
    {
      path: "src/new.py",
      change: "create",
      added_lines: 1,
      removed_lines: 0,
      diff: "@@ -0,0 +1 @@\n+y\n",
    },
  ],
  diff: "",
  snapshot_id: null,
  validation: null,
};

const { api } = vi.hoisted(() => ({
  api: {
    proposals: vi.fn(),
    validationConfig: vi.fn(),
    proposalAction: vi.fn(),
  },
}));

vi.mock("@/lib/api/endpoints", () => ({ api }));

vi.mock("sonner", () => ({ toast: { success: vi.fn(), error: vi.fn() } }));

const statusAfter = { apply: "applied", reject: "rejected", rollback: "rolled_back" } as const;

beforeEach(() => {
  queryClient.clear();
  vi.clearAllMocks();
  api.proposals.mockResolvedValue({ proposals: [proposal] });
  api.validationConfig.mockResolvedValue({ commands: [], trusted: true });
  // The backend may answer with Windows separators.
  api.proposalAction.mockImplementation(
    async (_root: string, _id: string, action: keyof typeof statusAfter) => ({
      ...proposal,
      status: statusAfter[action],
      files: proposal.files.map((file) => ({ ...file, path: file.path.replace("/", "\\") })),
    }),
  );
  useUiStore.setState({ codePanel: null, codePanelMaximized: false, codePanelOpenCount: 0 });
  useProjectStore.setState({
    activeProject: {
      name: "repo",
      root_directory: "A:/repo",
      storage_directory: "A:/repo/.rip",
    },
  } as never);
});

function renderPage() {
  return render(
    <QueryClientProvider client={queryClient}>
      <EditingPage />
    </QueryClientProvider>,
  );
}

describe("EditingPage", () => {
  it("opens a modified file in the code panel at its first changed line", async () => {
    renderPage();
    // The file's first render and first search by role take over 3 s on a busy machine.
    fireEvent.click(
      await screen.findByRole("button", { name: "src/old.py" }, { timeout: 15_000 }),
    );
    expect(useUiStore.getState().codePanel).toEqual({
      rootDirectory: "A:/repo",
      path: "src/old.py",
      line: 12,
    });
  }, 20_000);

  it("marks the selected proposal for assistive technology", async () => {
    renderPage();
    const row = await screen.findByRole("button", { name: /Tidy things/ });
    expect(row).toHaveAttribute("aria-current", "true");
  });

  it("shows a created file as plain text", async () => {
    renderPage();
    await screen.findByRole("button", { name: "src/old.py" });
    expect(screen.getByText("src/new.py")).toBeInTheDocument();
    expect(
      screen.queryByRole("button", { name: "src/new.py" }),
    ).not.toBeInTheDocument();
  });

  describe("after a change on disk", () => {
    // Another spelling of the project's root, as a path the panel might hold.
    const shown = { rootDirectory: "a:\\repo\\", path: "src/old.py", line: 3 };

    function showInPanel(target: typeof shown) {
      useUiStore.setState({ codePanel: target, codePanelOpenCount: 1 });
    }

    it("re-reads the file in the code panel when an apply changes it", async () => {
      showInPanel(shown);
      renderPage();

      fireEvent.click(await screen.findByRole("button", { name: "Apply" }));

      await waitFor(() => expect(useUiStore.getState().codePanelOpenCount).toBe(2));
      expect(useUiStore.getState().codePanel).toEqual(shown);
    });

    it("re-reads it after a rollback too", async () => {
      api.proposals.mockResolvedValue({ proposals: [{ ...proposal, status: "applied" }] });
      showInPanel(shown);
      renderPage();

      fireEvent.click(await screen.findByRole("button", { name: "Roll back" }));

      await waitFor(() => expect(useUiStore.getState().codePanelOpenCount).toBe(2));
    });

    it("leaves the panel alone for another file, another project, or a rejection", async () => {
      renderPage();
      const apply = await screen.findByRole("button", { name: "Apply" });
      const settled = () => waitFor(() => expect(apply).toBeEnabled());

      showInPanel({ ...shown, path: "src/other.py" });
      fireEvent.click(apply);
      await waitFor(() => expect(api.proposalAction).toHaveBeenCalledTimes(1));
      await settled();

      showInPanel({ ...shown, rootDirectory: "A:/elsewhere" });
      fireEvent.click(apply);
      await waitFor(() => expect(api.proposalAction).toHaveBeenCalledTimes(2));
      await settled();

      showInPanel(shown);
      fireEvent.click(screen.getByRole("button", { name: "Reject" }));
      await waitFor(() => expect(api.proposalAction).toHaveBeenCalledTimes(3));
      await settled();

      expect(useUiStore.getState().codePanelOpenCount).toBe(1);
    });
  });
});
