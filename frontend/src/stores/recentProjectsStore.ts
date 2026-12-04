import { create } from "zustand";
import { persist } from "zustand/middleware";
import type { ProjectInfo } from "@/types/api";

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
    { name: "rip-recent-projects" },
  ),
);
