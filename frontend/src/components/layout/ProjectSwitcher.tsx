import { ChevronDown } from "lucide-react";
import { useEffect, useId, useRef, useState } from "react";
import { useNavigate } from "react-router";
import { Button } from "@/components/ui/Button";
import { useProjectAvailability } from "@/lib/api/queries";
import { cn } from "@/lib/utils/cn";
import { useProjectStore } from "@/stores/projectStore";
import {
  projectKey,
  useRecentProjectsStore,
  type RecentProject,
} from "@/stores/recentProjectsStore";

function ProjectOption({
  project,
  active,
  onPick,
}: {
  project: RecentProject;
  active: boolean;
  onPick: (project: RecentProject) => void;
}) {
  const availability = useProjectAvailability(project.root_directory);
  const missing = availability === "missing";

  return (
    <li
      role="option"
      aria-selected={active}
      aria-disabled={missing ? "true" : undefined}
      tabIndex={missing ? -1 : 0}
      onClick={() => {
        if (!missing) onPick(project);
      }}
      onKeyDown={(event) => {
        if (!missing && (event.key === "Enter" || event.key === " ")) {
          event.preventDefault();
          onPick(project);
        }
      }}
      className={cn(
        "relative flex cursor-pointer flex-col gap-0.5 px-3 py-2 text-sm focus:outline-none focus-visible:bg-muted",
        missing ? "cursor-not-allowed text-muted-foreground" : "hover:bg-muted",
      )}
    >
      {/* An accent bar, as in the rail; a tinted fill would cost the grey path its contrast. */}
      {active ? (
        <span aria-hidden="true" className="absolute inset-y-1 left-0 w-0.5 rounded-r bg-accent" />
      ) : null}
      <span className="flex items-center justify-between gap-2">
        <span className="truncate font-medium">{project.name}</span>
        {missing ? <span className="shrink-0 text-xs text-warning">Missing</span> : null}
      </span>
      <span className="truncate font-mono text-xs text-muted-foreground">
        {project.root_directory}
      </span>
    </li>
  );
}

export function ProjectSwitcher() {
  const navigate = useNavigate();
  const listId = useId();
  const [open, setOpen] = useState(false);
  const containerRef = useRef<HTMLDivElement>(null);
  const activeProject = useProjectStore((state) => state.activeProject);
  const setActiveProject = useProjectStore((state) => state.setActiveProject);
  const projects = useRecentProjectsStore((state) => state.projects);
  const remember = useRecentProjectsStore((state) => state.remember);
  const activeKey = activeProject ? projectKey(activeProject.root_directory) : null;

  useEffect(() => {
    if (!open) return;
    function onKeyDown(event: KeyboardEvent) {
      if (event.key === "Escape") {
        setOpen(false);
        containerRef.current?.querySelector("button")?.focus();
      }
    }
    function onMouseDown(event: MouseEvent) {
      if (!containerRef.current?.contains(event.target as Node)) setOpen(false);
    }
    document.addEventListener("keydown", onKeyDown);
    document.addEventListener("mousedown", onMouseDown);
    return () => {
      document.removeEventListener("keydown", onKeyDown);
      document.removeEventListener("mousedown", onMouseDown);
    };
  }, [open]);

  function pick(project: RecentProject) {
    const { opened_at: _openedAt, ...info } = project;
    void _openedAt;
    setActiveProject(info);
    remember(info);
    setOpen(false);
  }

  return (
    <div ref={containerRef} className="relative min-w-0">
      <Button
        variant="ghost"
        size="sm"
        className="min-w-0 max-w-64"
        aria-haspopup="listbox"
        aria-expanded={open}
        aria-controls={open ? listId : undefined}
        aria-label={activeProject ? `Project: ${activeProject.name}` : "Open a project"}
        onClick={() => setOpen((value) => !value)}
      >
        <span className="truncate">{activeProject?.name ?? "Open a project"}</span>
        <ChevronDown className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
      </Button>
      {open ? (
        <div className="absolute left-0 top-full z-20 mt-1 w-80 max-w-[90vw] border border-border-strong bg-surface-raised shadow-md">
          <ul id={listId} role="listbox" aria-label="Recent projects" className="max-h-80 overflow-auto py-1">
            {projects.map((project) => (
              <ProjectOption
                key={projectKey(project.root_directory)}
                project={project}
                active={projectKey(project.root_directory) === activeKey}
                onPick={pick}
              />
            ))}
          </ul>
          <button
            type="button"
            className="block w-full border-t border-border px-3 py-2 text-left text-sm text-muted-foreground hover:bg-muted hover:text-foreground focus:outline-none focus-visible:bg-muted"
            onClick={() => {
              setOpen(false);
              navigate("/projects");
            }}
          >
            Open another folder…
          </button>
        </div>
      ) : null}
    </div>
  );
}
