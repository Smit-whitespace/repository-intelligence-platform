import type { ReactNode } from "react";

type KeyValueListProps = {
  items: { label: string; value: ReactNode }[];
};

export function KeyValueList({ items }: KeyValueListProps) {
  return (
    <dl className="divide-y divide-border text-sm">
      {items.map((item) => (
        <div key={item.label} className="flex items-baseline justify-between gap-4 py-2">
          <dt className="text-muted-foreground">{item.label}</dt>
          <dd className="min-w-0 break-words text-right text-foreground">{item.value}</dd>
        </div>
      ))}
    </dl>
  );
}
