import { beforeEach, describe, expect, it } from "vitest";
import { useUiStore } from "./uiStore";

const target = { rootDirectory: "A:/repo", path: "src/a.py", line: 3 };

beforeEach(() => {
  useUiStore.setState({ codePanel: null, codePanelMaximized: false, codePanelOpenCount: 0 });
});

describe("uiStore code panel", () => {
  it("opens a file and counts every opening, the same file included", () => {
    useUiStore.getState().openFile(target);
    useUiStore.getState().openFile(target);

    expect(useUiStore.getState().codePanel).toEqual(target);
    expect(useUiStore.getState().codePanelOpenCount).toBe(2);
  });

  it("toggles maximized", () => {
    useUiStore.getState().openFile(target);
    useUiStore.getState().toggleCodePanelMaximized();
    expect(useUiStore.getState().codePanelMaximized).toBe(true);

    useUiStore.getState().toggleCodePanelMaximized();
    expect(useUiStore.getState().codePanelMaximized).toBe(false);
  });

  it("closing clears the file and maximized", () => {
    useUiStore.getState().openFile(target);
    useUiStore.getState().toggleCodePanelMaximized();

    useUiStore.getState().closeCodePanel();

    expect(useUiStore.getState().codePanel).toBeNull();
    expect(useUiStore.getState().codePanelMaximized).toBe(false);
  });
});
