import { cn } from "@/lib/utils/cn";

/**
 * Added and removed lines are told apart by their tint and their +/-; the
 * text stays the foreground colour, which keeps AA contrast on the tints in
 * every theme (green or red text on them does not in Workbench light).
 */
export function DiffView({ diff }: { diff: string }) {
  const lines = diff.replace(/\n$/, "").split("\n");

  return (
    <pre className="max-h-[480px] overflow-auto rounded-[var(--radius-sm)] border border-border bg-code-background p-3 font-mono text-xs leading-relaxed">
      {lines.map((line, index) => (
        <div
          key={index}
          className={cn(
            "whitespace-pre",
            line.startsWith("+++") || line.startsWith("---")
              ? "text-muted-foreground"
              : line.startsWith("@@")
                ? "text-accent"
                : line.startsWith("+")
                  ? "bg-diff-add/20 text-foreground"
                  : line.startsWith("-")
                    ? "bg-diff-remove/20 text-foreground"
                    : "text-foreground",
          )}
        >
          {line || " "}
        </div>
      ))}
    </pre>
  );
}
