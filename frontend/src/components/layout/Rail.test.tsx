import { fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { beforeEach, describe, expect, it } from "vitest";
import { useUiStore } from "@/stores/uiStore";
import { Rail } from "./Rail";

const target = { rootDirectory: "A:/repo", path: "src/a.py", line: 3 };

beforeEach(() => {
  useUiStore.setState({ codePanel: target, codePanelMaximized: true, codePanelOpenCount: 1 });
});

describe("Rail", () => {
  it("brings back the current screen from under a maximized code panel", () => {
    render(
      <MemoryRouter initialEntries={["/chat"]}>
        <Rail />
      </MemoryRouter>,
    );

    fireEvent.click(screen.getByRole("link", { name: "Chat" }));

    expect(useUiStore.getState().codePanelMaximized).toBe(false);
    expect(useUiStore.getState().codePanel).toEqual(target);
  });

  it("has a Review item that goes to /review", () => {
    render(
      <MemoryRouter initialEntries={["/chat"]}>
        <Rail />
      </MemoryRouter>,
    );

    expect(screen.getByRole("link", { name: "Review" })).toHaveAttribute("href", "/review");
  });
});
