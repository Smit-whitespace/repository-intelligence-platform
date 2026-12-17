import {
  FolderGit2,
  LayoutDashboard,
  MessageSquare,
  PenTool,
  SearchCheck,
  Settings,
  type LucideIcon,
} from "lucide-react";
import { NavLink } from "react-router";
import { cn } from "@/lib/utils/cn";
import { useUiStore } from "@/stores/uiStore";

type RailItem = { to: string; label: string; icon: LucideIcon };

const items: RailItem[] = [
  { to: "/chat", label: "Chat", icon: MessageSquare },
  { to: "/editing", label: "Editing", icon: PenTool },
  { to: "/review", label: "Review", icon: SearchCheck },
  { to: "/dashboard", label: "Dashboard", icon: LayoutDashboard },
  { to: "/projects", label: "Projects", icon: FolderGit2 },
];

const settings: RailItem = { to: "/settings", label: "Settings", icon: Settings };

function RailLink({ to, label, icon: Icon }: RailItem) {
  const restoreCodePanel = useUiStore((state) => state.restoreCodePanel);

  return (
    <NavLink
      to={to}
      aria-label={label}
      title={label}
      // A maximized code panel covers the screen. Another screen restores it
      // (AppShell); so does the current screen's own item, which does not
      // navigate.
      onClick={() => restoreCodePanel()}
      className={({ isActive }) =>
        cn(
          "relative flex h-10 w-10 items-center justify-center rounded-md transition-colors",
          "text-muted-foreground hover:bg-muted hover:text-foreground",
          "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-focus",
          isActive && "bg-accent/10 text-foreground",
        )
      }
    >
      {({ isActive }) => (
        <>
          {isActive && (
            <span
              aria-hidden="true"
              className="absolute -left-2 top-2 h-6 w-0.5 rounded-r bg-accent"
            />
          )}
          <Icon className="h-5 w-5" aria-hidden="true" />
        </>
      )}
    </NavLink>
  );
}

export function Rail() {
  return (
    <nav
      aria-label="Primary"
      className="row-span-2 flex flex-col items-center border-r border-border bg-surface px-2 py-2"
    >
      {/* The screens sit mid-height, a shorter reach from the work in the
          middle of the window; Settings stays at the bottom. The top
          padding matches Settings' height, so the group centres on the
          window, not on the space above Settings. */}
      <div className="flex flex-1 flex-col items-center justify-center gap-1 pt-10">
        {items.map((item) => (
          <RailLink key={item.to} {...item} />
        ))}
      </div>
      <RailLink {...settings} />
    </nav>
  );
}
