import { act, render } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { useThemeStore } from "@/stores/themeStore";
import { ThemeProvider } from "./ThemeProvider";

type ChangeListener = (event: { matches: boolean }) => void;

const root = document.documentElement;

/** Mocks `prefers-color-scheme: dark`; `change` flips it like the OS would. */
function mockSystemDark(initiallyDark: boolean) {
  const listeners = new Set<ChangeListener>();
  const query = {
    matches: initiallyDark,
    addEventListener: (_type: "change", listener: ChangeListener) => {
      listeners.add(listener);
    },
    removeEventListener: (_type: "change", listener: ChangeListener) => {
      listeners.delete(listener);
    },
  };
  vi.stubGlobal("matchMedia", vi.fn(() => query));

  return {
    change(matches: boolean) {
      query.matches = matches;
      act(() => listeners.forEach((listener) => listener({ matches })));
    },
  };
}

describe("ThemeProvider", () => {
  afterEach(() => {
    vi.unstubAllGlobals();
    useThemeStore.persist.clearStorage();
    root.removeAttribute("data-theme");
    root.classList.remove("dark");
  });

  it("applies the chosen theme and marks dark themes", () => {
    useThemeStore.getState().setTheme("instrument");
    render(<ThemeProvider>content</ThemeProvider>);

    expect(root.dataset.theme).toBe("instrument");
    expect(root).toHaveClass("dark");

    act(() => useThemeStore.getState().setTheme("paper"));

    expect(root.dataset.theme).toBe("paper");
    expect(root).not.toHaveClass("dark");
  });

  it("follows the system scheme while the choice is system", () => {
    const system = mockSystemDark(true);
    useThemeStore.getState().setTheme("system");
    render(<ThemeProvider>content</ThemeProvider>);

    expect(root.dataset.theme).toBe("workbench-dark");
    expect(root).toHaveClass("dark");

    system.change(false);

    expect(root.dataset.theme).toBe("workbench-light");
    expect(root).not.toHaveClass("dark");
  });

  it("stops following the system once a theme is chosen", () => {
    const system = mockSystemDark(false);
    useThemeStore.getState().setTheme("system");
    render(<ThemeProvider>content</ThemeProvider>);

    act(() => useThemeStore.getState().setTheme("instrument"));
    system.change(true);

    expect(root.dataset.theme).toBe("instrument");
  });
});
