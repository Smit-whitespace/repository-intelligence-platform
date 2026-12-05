import { Wifi, WifiOff } from "lucide-react";
import { ProjectSwitcher } from "@/components/layout/ProjectSwitcher";
import { useBackendHealth, useSystemStatus } from "@/lib/api/queries";
import { useAuthStore } from "@/stores/authStore";

export function TopBar() {
  const signedIn = useAuthStore((state) => state.token !== null && !state.rejected);
  // /health needs no token, so "not signed in" is never shown as "backend down".
  const health = useBackendHealth();
  const { data } = useSystemStatus({ enabled: signedIn });
  const connected = health.data?.status === "healthy";

  return (
    <header className="flex items-center justify-between gap-4 border-b border-border bg-surface px-4">
      <div className="flex min-w-0 items-center gap-3">
        <img
          src="/logo.png"
          alt="RIP"
          title="Repository Intelligence Platform"
          className="h-6 w-6 shrink-0"
        />
        {/* Its project checks need the token; signed out there is nothing to switch. */}
        {signedIn ? <ProjectSwitcher /> : null}
      </div>
      <div className="flex min-w-0 items-center gap-4 text-xs text-muted-foreground">
        <div className="flex items-center gap-2">
          {connected ? (
            <Wifi className="h-3.5 w-3.5 text-success" aria-hidden="true" />
          ) : (
            <WifiOff className="h-3.5 w-3.5 text-danger" aria-hidden="true" />
          )}
          <span>
            {health.isLoading
              ? "Checking backend"
              : connected
                ? signedIn
                  ? "Backend connected"
                  : "Backend connected · not signed in"
                : health.isError
                  ? "Backend unavailable"
                  : "Backend status unknown"}
          </span>
        </div>
        <span className="min-w-0 truncate">
          {signedIn && data ? `${data.active_provider}: ${data.active_model}` : "No model"}
        </span>
      </div>
    </header>
  );
}
