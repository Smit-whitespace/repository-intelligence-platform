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

  it("shows a file in the Code tab, whichever tab was open", () => {
    useUiStore.getState().openFile(target);
    useUiStore.getState().showCodePanelTab("graph");
    expect(useUiStore.getState().codePanelTab).toBe("graph");

    useUiStore.getState().openFile({ ...target, path: "src/b.py" });
    expect(useUiStore.getState().codePanelTab).toBe("code");
  });

  it("toggles maximized", () => {
    useUiStore.getState().openFile(target);
    useUiStore.getState().toggleCodePanelMaximized();
    expect(useUiStore.getState().codePanelMaximized).toBe(true);

    useUiStore.getState().toggleCodePanelMaximized();
    expect(useUiStore.getState().codePanelMaximized).toBe(false);
  });

  it("reads the shown file again when a change touches it, however its path is spelled", () => {
    useUiStore.getState().openFile({ rootDirectory: "A:/Repo", path: "src/a.py", line: 3 });

    useUiStore.getState().reloadIfShown("a:\\repo\\", ["docs/b.md", "./src\\a.py"]);
    expect(useUiStore.getState().codePanelOpenCount).toBe(2);
    expect(useUiStore.getState().codePanel).toEqual({
      rootDirectory: "A:/Repo",
      path: "src/a.py",
      line: 3,
    });

    useUiStore.getState().reloadIfShown("A:/Repo", ["src/b.py"]);
    useUiStore.getState().reloadIfShown("A:/Other", ["src/a.py"]);
    expect(useUiStore.getState().codePanelOpenCount).toBe(2);
  });

  it("keeps case for files outside a drive path, and does nothing with the panel closed", () => {
    useUiStore.getState().reloadIfShown("/home/u/repo", ["src/A.py"]);
    expect(useUiStore.getState().codePanelOpenCount).toBe(0);

    useUiStore.getState().openFile({ rootDirectory: "/home/u/repo", path: "src/A.py", line: null });
    useUiStore.getState().reloadIfShown("/home/u/repo", ["src/a.py"]);
    expect(useUiStore.getState().codePanelOpenCount).toBe(1);
  });

  it("closing clears the file and maximized", () => {
    useUiStore.getState().openFile(target);
    useUiStore.getState().toggleCodePanelMaximized();

    useUiStore.getState().closeCodePanel();

    expect(useUiStore.getState().codePanel).toBeNull();
    expect(useUiStore.getState().codePanelMaximized).toBe(false);
  });
});
