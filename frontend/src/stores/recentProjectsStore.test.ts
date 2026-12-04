import { beforeEach, describe, expect, it } from "vitest";
import {
  MAX_RECENT_PROJECTS,
  projectKey,
  useRecentProjectsStore,
} from "./recentProjectsStore";

function info(root: string, name = "p") {
  return {
    name,
    root_directory: root,
    storage_directory: `${root}/.rip`,
    created_at: "2026-01-01T00:00:00Z",
  };
}

beforeEach(() => {
  useRecentProjectsStore.setState({ projects: [] });
});

describe("projectKey", () => {
  it("treats two spellings of one Windows path as the same project", () => {
    expect(projectKey("A:\\repo\\")).toBe(projectKey("a:/repo"));
  });

  it("keeps case on paths without a drive letter", () => {
    expect(projectKey("/home/u/Repo")).not.toBe(projectKey("/home/u/repo"));
  });

  it("keeps the root and a drive root", () => {
    expect(projectKey("/")).toBe("/");
    expect(projectKey("A:/")).toBe("a:/");
    expect(projectKey("A:\\")).toBe("a:/");
  });
});

describe("useRecentProjectsStore", () => {
  it("holds one entry for two spellings, latest first", () => {
    const { remember } = useRecentProjectsStore.getState();
    remember(info("A:\\repo"), new Date("2026-02-01T00:00:00Z"));
    remember(info("B:/other"), new Date("2026-02-02T00:00:00Z"));
    remember(info("a:/repo/"), new Date("2026-02-03T00:00:00Z"));

    const { projects } = useRecentProjectsStore.getState();
    expect(projects).toHaveLength(2);
    expect(projects[0].root_directory).toBe("a:/repo/");
    expect(projects[0].opened_at).toBe("2026-02-03T00:00:00.000Z");
  });

  it("keeps at most ten, dropping the oldest", () => {
    const { remember } = useRecentProjectsStore.getState();
    for (let i = 0; i < MAX_RECENT_PROJECTS + 1; i += 1) {
      remember(info(`/p/${i}`), new Date(2026, 0, i + 1));
    }

    const { projects } = useRecentProjectsStore.getState();
    expect(projects).toHaveLength(10);
    expect(projects[0].root_directory).toBe("/p/10");
    expect(projects.some((p) => p.root_directory === "/p/0")).toBe(false);
  });

  it("removes an entry by key", () => {
    const { remember, remove } = useRecentProjectsStore.getState();
    remember(info("A:/repo"));
    remember(info("/x"));
    remove("a:\\repo\\");

    expect(useRecentProjectsStore.getState().projects.map((p) => p.root_directory)).toEqual(["/x"]);
  });
});

describe("rehydration", () => {
  const good = {
    name: "p",
    root_directory: "/p",
    storage_directory: "/p/.rip",
    created_at: "2026-01-01T00:00:00Z",
    opened_at: "2026-02-01T00:00:00.000Z",
  };

  async function rehydrateWith(state: unknown) {
    localStorage.setItem("rip-recent-projects", JSON.stringify({ state, version: 0 }));
    await useRecentProjectsStore.persist.rehydrate();
    return useRecentProjectsStore.getState().projects;
  }

  it("falls back to an empty list for a wrong shape", async () => {
    expect(await rehydrateWith({ projects: "x" })).toEqual([]);
    expect(await rehydrateWith(null)).toEqual([]);
  });

  it("keeps only well-formed entries", async () => {
    const projects = await rehydrateWith({
      projects: [null, {}, { ...good, root_directory: 3 }, good],
    });
    expect(projects).toEqual([good]);
  });
});
