import type { RepositoryEntry } from "@/types/api";

export type LanguageStat = { language: string; files: number; bytes: number };

export type RepositoryStats = {
  files: number;
  textFiles: number;
  languages: LanguageStat[];
  largest: RepositoryEntry[];
  recent: RepositoryEntry[];
};

/** Statistics shown on the Dashboard, derived from a repository scan. */
export function repositoryStats(entries: RepositoryEntry[], limit = 8): RepositoryStats {
  const files = entries.filter((entry) => !entry.is_directory);

  const byLanguage = new Map<string, LanguageStat>();
  for (const entry of files) {
    if (!entry.language) continue;
    const stat = byLanguage.get(entry.language) ?? {
      language: entry.language,
      files: 0,
      bytes: 0,
    };
    stat.files += 1;
    stat.bytes += entry.size_bytes ?? 0;
    byLanguage.set(entry.language, stat);
  }

  return {
    files: files.length,
    textFiles: files.filter((entry) => entry.is_text_file).length,
    languages: [...byLanguage.values()].sort(
      (left, right) => right.files - left.files || right.bytes - left.bytes,
    ),
    largest: [...files]
      .sort((left, right) => (right.size_bytes ?? 0) - (left.size_bytes ?? 0))
      .slice(0, limit),
    recent: files
      .filter((entry) => entry.modified_at)
      .sort((left, right) =>
        String(right.modified_at).localeCompare(String(left.modified_at)),
      )
      .slice(0, limit),
  };
}
