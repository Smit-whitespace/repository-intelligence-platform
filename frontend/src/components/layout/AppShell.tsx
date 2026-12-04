import { Outlet } from "react-router";
import { SignIn } from "@/components/common/SignIn";
import { useAuthStore } from "@/stores/authStore";
import { Rail } from "./Rail";
import { TopBar } from "./TopBar";

export function AppShell() {
  const signedIn = useAuthStore((state) => state.token !== null && !state.rejected);

  return (
    <div className="grid min-h-screen grid-cols-[56px_minmax(0,1fr)] grid-rows-[48px_1fr] bg-background text-foreground">
      <Rail />
      <TopBar />
      <main className="overflow-auto p-8">{signedIn ? <Outlet /> : <SignIn />}</main>
    </div>
  );
}
