import { act, render, screen } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { useAuthStore } from "@/stores/authStore";
import { useUiStore } from "@/stores/uiStore";
import { AppShell } from "./AppShell";

vi.mock("./Rail", () => ({ Rail: () => <nav aria-label="Primary" /> }));
vi.mock("./TopBar", () => ({ TopBar: () => <header /> }));
vi.mock("@/features/code/CodePanel", () => ({
  CodePanel: ({ className }: { className?: string }) => (
    <aside aria-label="Code panel" className={className} />
  ),
}));

const target = { rootDirectory: "A:/repo", path: "src/a.py", line: 3 };

beforeEach(() => {
  useAuthStore.setState({ token: "token", rejected: false });
  useUiStore.setState({ codePanel: null, codePanelMaximized: false, codePanelOpenCount: 0 });
});

function renderShell() {
  render(
    <MemoryRouter>
      <Routes>
        <Route element={<AppShell />}>
          <Route index element={<p>screen content</p>} />
        </Route>
      </Routes>
    </MemoryRouter>,
  );
  return screen.getByRole("main");
}

describe("AppShell", () => {
  it("shows no code panel until a file is opened", () => {
    renderShell();

    expect(screen.queryByRole("complementary", { name: "Code panel" })).not.toBeInTheDocument();
  });

  it("shows the code panel beside the screen when a file is opened", () => {
    const main = renderShell();
    act(() => useUiStore.getState().openFile(target));

    expect(screen.getByRole("complementary", { name: "Code panel" })).toBeInTheDocument();
    expect(main).not.toHaveClass("invisible");
  });

  it("keeps the screen mounted, out of sight, while the panel is maximized", () => {
    const main = renderShell();
    act(() => {
      useUiStore.getState().openFile(target);
      useUiStore.getState().toggleCodePanelMaximized();
    });

    expect(main).toBeInTheDocument();
    expect(main).toHaveTextContent("screen content");
    expect(main).toHaveClass("invisible");
    // Over the screen's cell and the panel's: the whole main area.
    expect(screen.getByRole("complementary", { name: "Code panel" })).toHaveClass(
      "col-span-2",
      "col-start-1",
      "row-start-1",
    );

    act(() => useUiStore.getState().toggleCodePanelMaximized());
    expect(main).not.toHaveClass("invisible");
  });

  it("shows no code panel while signed out", () => {
    useAuthStore.setState({ token: null });
    renderShell();
    act(() => useUiStore.getState().openFile(target));

    expect(screen.queryByRole("complementary", { name: "Code panel" })).not.toBeInTheDocument();
  });
});
