import { Toaster } from "sonner";
import { DARK_THEMES } from "@/theme/resolveTheme";
import { useResolvedTheme } from "@/theme/useResolvedTheme";

/**
 * Toasts, bottom right, drawn with the theme's tokens. Sonner's own styles
 * are off (`unstyled`): its palette is one white or black toast for every
 * theme. Its light or dark mode still follows the app theme, for the few
 * colours it sets regardless.
 */
export function AppToaster() {
  const theme = useResolvedTheme();

  return (
    <Toaster
      position="bottom-right"
      theme={DARK_THEMES.has(theme) ? "dark" : "light"}
      toastOptions={{
        unstyled: true,
        classNames: {
          toast:
            "flex w-full items-center gap-2 rounded-[var(--radius-sm)] border border-border-strong bg-surface-raised px-4 py-3 font-sans text-sm text-foreground shadow-md",
          title: "font-medium",
          description: "text-muted-foreground",
          icon: "flex shrink-0 items-center [&_svg]:h-4 [&_svg]:w-4",
          success: "[&_[data-icon]]:text-success",
          error: "[&_[data-icon]]:text-danger",
          warning: "[&_[data-icon]]:text-warning",
          info: "[&_[data-icon]]:text-accent",
        },
      }}
    />
  );
}
