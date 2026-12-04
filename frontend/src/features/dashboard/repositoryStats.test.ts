import { describe, expect, it } from "vitest";
import type { RepositoryEntry } from "@/types/api";
import { repositoryStats } from "./repositoryStats";

function entry(path: string, over: Partial<RepositoryEntry> = {}): RepositoryEntry {
  return {
    name: path,
    relative_path: path,
    is_directory: false,
    size_bytes: 0,
    modified_at: null,
    language: null,
    sha256: null,
    is_text_file: true,
    mime_type: null,
    ...over,
  };
}

describe("repositoryStats", () => {
  const entries = [
    entry("a.py", { language: "python", size_bytes: 10, modified_at: "2026-01-01T00:00:00Z" }),
    entry("b.py", { language: "python", size_bytes: 30, modified_at: "2026-03-01T00:00:00Z" }),
    entry("c.ts", { language: "typescript", size_bytes: 20, is_text_file: false }),
    entry("src", { is_directory: true }),
  ];

  it("counts files and text files, ignoring directories", () => {
    const stats = repositoryStats(entries);
    expect(stats.files).toBe(3);
    expect(stats.textFiles).toBe(2);
  });

  it("sorts languages by files, then bytes", () => {
    const stats = repositoryStats(entries);
    expect(stats.languages).toEqual([
      { language: "python", files: 2, bytes: 40 },
      { language: "typescript", files: 1, bytes: 20 },
    ]);
  });

  it("lists the largest and the most recently changed files", () => {
    const stats = repositoryStats(entries);
    expect(stats.largest[0].relative_path).toBe("b.py");
    expect(stats.recent.map((e) => e.relative_path)).toEqual(["b.py", "a.py"]);
  });

  it("honours the limit", () => {
    expect(repositoryStats(entries, 1).largest).toHaveLength(1);
  });
});
