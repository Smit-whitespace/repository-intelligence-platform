import { KeyRound } from "lucide-react";
import { useState } from "react";
import { Button } from "@/components/ui/Button";
import { Input } from "@/components/ui/Field";
import { Panel } from "@/components/ui/Panel";
import { queryClient } from "@/lib/api/queryClient";
import { retrySignIn, useAuthStore } from "@/stores/authStore";

/** Shown until the app has an API token the backend accepts (ADR-0020). */
export function SignIn() {
  // Only a token that was sent can have been rejected.
  const rejected = useAuthStore((state) => state.rejected && state.token !== null);
  const linkError = useAuthStore((state) => state.linkError);
  const canRetry = useAuthStore((state) => state.canRetry);
  const setToken = useAuthStore((state) => state.setToken);
  const [value, setValue] = useState("");
  const [retrying, setRetrying] = useState(false);

  return (
    <Panel className="animate-fade-in mx-auto max-w-xl">
      <div className="flex items-center gap-2">
        <KeyRound className="h-4 w-4 text-accent" aria-hidden="true" />
        <h1 className="text-base font-semibold text-foreground">Sign in to RIP</h1>
      </div>
      <p className="mt-3 text-sm text-muted-foreground">
        {rejected
          ? "The backend did not accept the saved token. It may have been replaced."
          : "The RIP backend only answers this app once it has your API token."}
      </p>
      {linkError ? (
        <div className="mt-3 flex flex-col gap-2 md:flex-row md:items-center md:justify-between">
          <p role="alert" className="text-sm text-warning">
            {linkError}
          </p>
          {canRetry ? (
            <Button
              variant="secondary"
              className="h-8 shrink-0 px-3"
              disabled={retrying}
              onClick={() => {
                setRetrying(true);
                void retrySignIn().finally(() => {
                  setRetrying(false);
                  void queryClient.invalidateQueries();
                });
              }}
            >
              {retrying ? "Trying…" : "Try again"}
            </Button>
          ) : null}
        </div>
      ) : null}
      <p className="mt-3 text-sm text-muted-foreground">
        Open the sign-in link the backend printed when it started (the{" "}
        <code className="break-anywhere font-mono text-xs text-foreground">
          open_this_link
        </code>{" "}
        line; it works in one browser tab, for ten minutes), or paste the token from{" "}
        <code className="break-anywhere font-mono text-xs text-foreground">
          ~/.rip/api.token
        </code>
        .
      </p>
      <form
        className="mt-4 flex flex-col gap-3 md:flex-row"
        onSubmit={(event) => {
          event.preventDefault();

          if (!value.trim()) {
            return;
          }

          setToken(value);
          setValue("");
          void queryClient.invalidateQueries();
        }}
      >
        <label htmlFor="apiToken" className="sr-only">
          API token
        </label>
        <Input
          id="apiToken"
          type="password"
          autoComplete="off"
          value={value}
          onChange={(event) => setValue(event.target.value)}
          placeholder="Paste the API token"
          className="h-10 min-w-0 flex-1"
        />
        <Button type="submit" disabled={!value.trim()}>
          Sign in
        </Button>
      </form>
    </Panel>
  );
}
