import { QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen } from "@testing-library/react";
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

vi.mock("@/lib/api/endpoints", () => ({
  api: {
    proposals: vi.fn(async () => ({ proposals: [proposal] })),
    validationConfig: vi.fn(async () => ({ commands: [], trusted: true })),
  },
}));

vi.mock("sonner", () => ({ toast: { success: vi.fn(), error: vi.fn() } }));

beforeEach(() => {
  queryClient.clear();
  useUiStore.setState({ codePanel: null, codePanelMaximized: false });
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
    fireEvent.click(await screen.findByRole("button", { name: "src/old.py" }));
    expect(useUiStore.getState().codePanel).toEqual({
      rootDirectory: "A:/repo",
      path: "src/old.py",
      line: 12,
    });
  });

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
});
