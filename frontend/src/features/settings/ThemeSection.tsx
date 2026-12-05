import { Panel } from "@/components/ui/Panel";
import { useThemeStore } from "@/stores/themeStore";
import type { ThemeChoice } from "@/theme/resolveTheme";

const options: { value: ThemeChoice; label: string; note?: string }[] = [
  { value: "system", label: "System" },
  { value: "workbench-light", label: "Workbench light" },
  { value: "workbench-dark", label: "Workbench dark" },
  { value: "paper", label: "Paper", note: "light only" },
  { value: "instrument", label: "Instrument", note: "dark only" },
];

export function ThemeSection() {
  const theme = useThemeStore((state) => state.theme);
  const setTheme = useThemeStore((state) => state.setTheme);

  return (
    <Panel title="Theme">
      <div role="radiogroup" aria-label="Theme" className="space-y-2">
        {options.map((option) => (
          <label
            key={option.value}
            className="flex cursor-pointer items-center gap-3 text-sm text-foreground"
          >
            <input
              type="radio"
              name="theme"
              value={option.value}
              checked={theme === option.value}
              onChange={() => setTheme(option.value)}
              className="h-4 w-4 accent-accent focus-visible:ring-2 focus-visible:ring-focus"
            />
            <span>{option.label}</span>
            {option.note ? (
              <span className="text-xs text-muted-foreground">{option.note}</span>
            ) : null}
          </label>
        ))}
      </div>
    </Panel>
  );
}
