import { AlertTriangle } from "lucide-react";
import { ApiError } from "@/lib/api/errors";

type ApiErrorStateProps = {
  error: unknown;
};

export function ApiErrorState({ error }: ApiErrorStateProps) {
  const message =
    error instanceof ApiError
      ? error.message
      : "The backend request could not be completed.";

  return (
    <div
      className="flex min-h-32 flex-col items-center justify-center gap-3 rounded-[var(--radius)] border border-danger/40 bg-surface p-8 text-center"
    >
      <AlertTriangle className="h-5 w-5 text-danger" aria-hidden="true" />
      <h2 className="text-sm font-semibold text-foreground">Request failed</h2>
      <p className="max-w-md text-sm leading-relaxed text-muted-foreground">{message}</p>
    </div>
  );
}
