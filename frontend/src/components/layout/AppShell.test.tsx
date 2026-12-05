import { act, fireEvent, render, screen } from "@testing-library/react";
import { Link, MemoryRouter, Route, Routes } from "react-router";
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

function renderShell(path = "/") {
  render(
    <MemoryRouter initialEntries={[path]}>
      <Routes>
        <Route element={<AppShell />}>
          <Route index element={<p>screen content</p>} />
          <Route
            path="a"
            element={
              <>
                <p>screen a</p>
                <Link to="/b">to b</Link>
                <Link to="/a?tab=2">same screen, another query</Link>
              </>
            }
          />
          <Route path="b" element={<p>screen b</p>} />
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

  it("opens each screen at its top", () => {
    const main = renderShell("/a");
    main.scrollTop = 627;

    fireEvent.click(screen.getByRole("link", { name: "to b" }));

    expect(screen.getByText("screen b")).toBeInTheDocument();
    expect(main.scrollTop).toBe(0);
  });

  it("keeps the screen's scroll position for a query change and while maximizing", () => {
    const main = renderShell("/a");
    main.scrollTop = 300;

    fireEvent.click(screen.getByRole("link", { name: "same screen, another query" }));
    expect(main.scrollTop).toBe(300);

    act(() => {
      useUiStore.getState().openFile(target);
      useUiStore.getState().toggleCodePanelMaximized();
    });
    act(() => useUiStore.getState().toggleCodePanelMaximized());
    expect(main.scrollTop).toBe(300);
  });

  it("restores a maximized panel when another screen opens, so the screen shows", () => {
    const main = renderShell("/a");
    act(() => {
      useUiStore.getState().openFile(target);
      useUiStore.getState().toggleCodePanelMaximized();
    });

    fireEvent.click(screen.getByRole("link", { name: "same screen, another query" }));
    expect(main).toHaveClass("invisible");

    fireEvent.click(screen.getByRole("link", { name: "to b" }));

    expect(useUiStore.getState().codePanelMaximized).toBe(false);
    expect(main).not.toHaveClass("invisible");
    expect(screen.getByRole("complementary", { name: "Code panel" })).toBeInTheDocument();
  });
});
