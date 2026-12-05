import { create } from "zustand";
import { persist } from "zustand/middleware";
import type { ProjectInfo } from "@/types/api";
import { useProjectStore } from "./projectStore";

export const MAX_RECENT_PROJECTS = 10;

export type RecentProject = ProjectInfo & { opened_at: string };

type RecentProjectsState = {
  projects: RecentProject[];
  remember: (project: ProjectInfo, now?: Date) => void;
  remove: (rootDirectory: string) => void;
};

/**
 * Identity of a project folder. Two spellings of one path (`A:\repo\`,
 * `a:/repo`) share a key; Windows drive paths are case-insensitive, others are not.
 */
export function projectKey(rootDirectory: string): string {
  let key = rootDirectory.replace(/\\/g, "/");
  if (key.length > 1 && key.endsWith("/") && !/^[A-Za-z]:\/$/.test(key)) {
    key = key.replace(/\/+$/, "");
    if (key === "") key = "/";
  }
  return /^[A-Za-z]:/.test(key) ? key.toLowerCase() : key;
}

const REQUIRED_FIELDS = [
  "name",
  "root_directory",
  "storage_directory",
  "created_at",
  "opened_at",
] as const;

function isRecentProject(value: unknown): value is RecentProject {
  if (typeof value !== "object" || value === null) return false;
  const record = value as Record<string, unknown>;
  return REQUIRED_FIELDS.every((field) => typeof record[field] === "string");
}

// Storage is user-editable; a malformed value must never reach the top bar.
function validProjects(persisted: unknown): RecentProject[] {
  const projects = (persisted as { projects?: unknown } | null)?.projects;
  return Array.isArray(projects)
    ? projects.filter(isRecentProject).slice(0, MAX_RECENT_PROJECTS)
    : [];
}

/**
 * The stored list, or, when it is empty, the active project: a user who
 * upgrades from before the list existed has an active project and no list,
 * and would otherwise find the switcher and the Projects screen empty.
 */
function storedOrActive(persisted: unknown): RecentProject[] {
  const stored = validProjects(persisted);
  const active = useProjectStore.getState().activeProject;
  if (stored.length > 0 || active === null) {
    return stored;
  }
  return [{ ...active, opened_at: new Date().toISOString() }].filter(isRecentProject);
}

export const useRecentProjectsStore = create<RecentProjectsState>()(
  persist(
    (set) => ({
      projects: [],
      remember: (project, now = new Date()) =>
        set((state) => {
          const key = projectKey(project.root_directory);
          const others = state.projects.filter(
            (entry) => projectKey(entry.root_directory) !== key,
          );
          return {
            projects: [{ ...project, opened_at: now.toISOString() }, ...others].slice(
              0,
              MAX_RECENT_PROJECTS,
            ),
          };
        }),
      remove: (rootDirectory) =>
        set((state) => {
          const key = projectKey(rootDirectory);
          return {
            projects: state.projects.filter(
              (entry) => projectKey(entry.root_directory) !== key,
            ),
          };
        }),
    }),
    {
      name: "rip-recent-projects",
      merge: (persisted, current) => ({ ...current, projects: storedOrActive(persisted) }),
    },
  ),
);

/** Makes a recent project the active one and moves it to the top of the list. */
export function openRecentProject(project: RecentProject, now = new Date()) {
  const info: ProjectInfo = {
    name: project.name,
    root_directory: project.root_directory,
    storage_directory: project.storage_directory,
    created_at: project.created_at,
  };
  useProjectStore.getState().setActiveProject(info);
  useRecentProjectsStore.getState().remember(info, now);
}
