import { useEffect, useRef, useState } from "react";
import { Button } from "./Button";

type CopyState = "idle" | "copied" | "failed";

type CopyBlockProps = {
  label: string;
  value: string;
};

export function CopyBlock({ label, value }: CopyBlockProps) {
  const [state, setState] = useState<CopyState>("idle");
  const timer = useRef<ReturnType<typeof setTimeout> | undefined>(undefined);

  useEffect(() => () => clearTimeout(timer.current), []);

  function finish(next: CopyState) {
    setState(next);
    clearTimeout(timer.current);
    timer.current = setTimeout(() => setState("idle"), 2000);
  }

  function copy() {
    navigator.clipboard.writeText(value).then(
      () => finish("copied"),
      () => finish("failed"),
    );
  }

  return (
    <div className="rounded-[var(--radius-sm)] border border-border bg-code-background">
      <div className="flex items-center justify-between gap-3 border-b border-border px-3 py-1.5">
        <span className="text-xs text-muted-foreground">{label}</span>
        <Button variant="ghost" size="sm" onClick={copy}>
          {state === "copied" ? "Copied" : state === "failed" ? "Copy failed" : "Copy"}
        </Button>
      </div>
      <pre className="overflow-x-auto p-3 font-mono text-xs text-foreground">{value}</pre>
    </div>
  );
}
