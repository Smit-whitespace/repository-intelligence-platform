import { act, render, screen } from "@testing-library/react";
import { toast } from "sonner";
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { useThemeStore } from "@/stores/themeStore";
import { AppToaster } from "./AppToaster";

beforeEach(() => {
  useThemeStore.getState().setTheme("workbench-dark");
});

afterEach(() => {
  act(() => {
    toast.dismiss();
  });
  useThemeStore.persist.clearStorage();
});

async function showToast(message: string) {
  act(() => {
    toast.success(message);
  });
  const title = await screen.findByText(message);
  const item = title.closest("[data-sonner-toast]");
  const list = title.closest("[data-sonner-toaster]");
  if (!(item instanceof HTMLElement) || !(list instanceof HTMLElement)) {
    throw new Error("the toast is not inside a sonner toaster");
  }
  return { item, list };
}

describe("AppToaster", () => {
  it("draws toasts with the theme's tokens, not sonner's own palette", async () => {
    render(<AppToaster />);
    const { item } = await showToast("Saved");

    expect(item).toHaveAttribute("data-styled", "false");
    expect(item).not.toHaveAttribute("data-rich-colors", "true");
    expect(item).toHaveClass("bg-surface-raised", "text-foreground", "border-border-strong");
  });

  it("follows the light or dark side of the app theme", async () => {
    useThemeStore.getState().setTheme("instrument");
    render(<AppToaster />);
    const { list } = await showToast("Dark");
    expect(list).toHaveAttribute("data-sonner-theme", "dark");

    act(() => useThemeStore.getState().setTheme("paper"));
    expect(list).toHaveAttribute("data-sonner-theme", "light");
  });
});
