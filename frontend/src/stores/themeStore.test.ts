import { afterEach, describe, expect, it, vi } from "vitest";
import { useThemeStore } from "./themeStore";

const STORAGE_KEY = "rip-theme";

/** Rehydrates the store from `stored`, starting from a theme no case expects. */
async function rehydrateFrom(stored: string) {
  useThemeStore.setState({ theme: "paper" });
  localStorage.setItem(STORAGE_KEY, stored);
  await useThemeStore.persist.rehydrate();
  return useThemeStore.getState().theme;
}

describe("themeStore", () => {
  afterEach(() => {
    useThemeStore.persist.clearStorage();
  });

  it("defaults to Workbench dark", async () => {
    localStorage.removeItem(STORAGE_KEY);
    vi.resetModules();

    const { useThemeStore: freshStore } = await import("./themeStore");

    expect(freshStore.getState().theme).toBe("workbench-dark");
  });

  it("stores the chosen theme at version 1", () => {
    useThemeStore.getState().setTheme("instrument");

    expect(useThemeStore.getState().theme).toBe("instrument");
    expect(JSON.parse(localStorage.getItem(STORAGE_KEY) ?? "null")).toEqual({
      state: { theme: "instrument" },
      version: 1,
    });
  });

  it.each([
    ["light", "workbench-light"],
    ["dark", "workbench-dark"],
    ["system", "system"],
    ["neon", "workbench-dark"],
  ])("migrates a stored %s theme to %s", async (stored, expected) => {
    const theme = await rehydrateFrom(
      JSON.stringify({ state: { theme: stored }, version: 0 }),
    );

    expect(theme).toBe(expected);
    expect(JSON.parse(localStorage.getItem(STORAGE_KEY) ?? "null")).toEqual({
      state: { theme: expected },
      version: 1,
    });
  });

  it("keeps a known theme stored at the current version", async () => {
    expect(await rehydrateFrom('{"state":{"theme":"instrument"},"version":1}')).toBe(
      "instrument",
    );
  });

  it("replaces an unknown theme stored at the current version", async () => {
    expect(await rehydrateFrom('{"state":{"theme":"neon"},"version":1}')).toBe(
      "workbench-dark",
    );
  });
});
