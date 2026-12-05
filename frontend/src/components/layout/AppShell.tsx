import { useLayoutEffect, useRef } from "react";
import { Outlet, useLocation } from "react-router";
import { SignIn } from "@/components/common/SignIn";
import { CodePanel } from "@/features/code/CodePanel";
import { cn } from "@/lib/utils/cn";
import { useAuthStore } from "@/stores/authStore";
import { useUiStore } from "@/stores/uiStore";
import { Rail } from "./Rail";
import { TopBar } from "./TopBar";

/**
 * The shell fills the window exactly; the main area and the code panel
 * each scroll on their own, which gives Monaco a bounded height.
 */
export function AppShell() {
  const signedIn = useAuthStore((state) => state.token !== null && !state.rejected);
  const codePanelOpen = useUiStore((state) => state.codePanel !== null);
  const maximized = useUiStore((state) => state.codePanelMaximized);
  const restoreCodePanel = useUiStore((state) => state.restoreCodePanel);
  const showPanel = signedIn && codePanelOpen;
  const { pathname } = useLocation();
  const mainRef = useRef<HTMLElement>(null);

  // `main` scrolls, and outlives the screens in it: another screen starts
  // at its top, and a maximized panel steps aside so the screen shows. A
  // new query on the same screen, or maximizing, keeps the position.
  useLayoutEffect(() => {
    if (mainRef.current) mainRef.current.scrollTop = 0;
    restoreCodePanel();
  }, [pathname, restoreCodePanel]);

  return (
    <div className="grid h-screen grid-cols-[56px_minmax(0,1fr)] grid-rows-[48px_minmax(0,1fr)] overflow-hidden bg-background text-foreground">
      <Rail />
      <TopBar />
      <div
        className={cn(
          "grid min-h-0 min-w-0 grid-rows-[minmax(0,1fr)]",
          showPanel
            ? "grid-cols-[minmax(0,1fr)_minmax(360px,45%)]"
            : "grid-cols-[minmax(0,1fr)]",
        )}
      >
        {/*
          While the panel is maximized it spans both columns over the screen,
          which stays laid out at its width but invisible (not display:none),
          so it keeps its state and its scroll position.
        */}
        <main
          ref={mainRef}
          className={cn(
            "col-start-1 row-start-1 min-h-0 overflow-auto p-8",
            showPanel && maximized && "invisible",
          )}
        >
          {signedIn ? <Outlet /> : <SignIn />}
        </main>
        {showPanel && (
          <CodePanel className={maximized ? "col-span-2 col-start-1 row-start-1" : undefined} />
        )}
      </div>
    </div>
  );
}
