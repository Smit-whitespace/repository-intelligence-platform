import { useMemo, useState } from "react";
import { Link } from "react-router";
import { ApiErrorState } from "@/components/common/ApiErrorState";
import { EmptyState } from "@/components/common/EmptyState";
import { LoadingState } from "@/components/common/LoadingState";
import { Button } from "@/components/ui/Button";
import { Label, Select } from "@/components/ui/Field";
import { KeyValueList } from "@/components/ui/KeyValueList";
import { PageHeader } from "@/components/ui/PageHeader";
import { Panel } from "@/components/ui/Panel";
import { Table, TBody, Td, Th, THead, Tr } from "@/components/ui/Table";
import {
  useActiveModel,
  useBackendHealth,
  useIndexStatus,
  useModels,
  useProjectAvailability,
  useProjectInfo,
  useIsRescanning,
  useRepositoryIndex,
  useRescanRepository,
  useSystemStatus,
  useSystemVersion,
} from "@/lib/api/queries";
import { formatBytes, formatDate } from "@/lib/utils/format";
import { useProjectStore } from "@/stores/projectStore";
import { projectKey, useRecentProjectsStore } from "@/stores/recentProjectsStore";
import { useUiStore } from "@/stores/uiStore";
import type { ProjectInfo, RepositoryEntry } from "@/types/api";
import { indexingLabel } from "./indexingLabel";
import { repositoryStats } from "./repositoryStats";

export function DashboardPage() {
  const health = useBackendHealth();
  const status = useSystemStatus();
  const version = useSystemVersion();
  const activeModel = useActiveModel();
  const models = useModels();
  const activeProject = useProjectStore((state) => state.activeProject);
  const recentProjects = useRecentProjectsStore((state) => state.projects);
  const [chosenKey, setChosenKey] = useState<string | null>(null);

  // The active project is listed even when it is not among the recents.
  const options = useMemo(() => {
    const list: ProjectInfo[] = [];
    const seen = new Set<string>();
    for (const project of [...(activeProject ? [activeProject] : []), ...recentProjects]) {
      const key = projectKey(project.root_directory);
      if (seen.has(key)) continue;
      seen.add(key);
      list.push(project);
    }
    return list;
  }, [activeProject, recentProjects]);

  const defaultKey = activeProject
    ? projectKey(activeProject.root_directory)
    : options[0]
      ? projectKey(options[0].root_directory)
      : null;
  const selected =
    options.find((project) => projectKey(project.root_directory) === (chosenKey ?? defaultKey)) ??
    options[0] ??
    null;
  const selectedRoot = selected?.root_directory ?? null;
  // Only a folder known to exist has its index state read.
  const available = useProjectAvailability(selectedRoot) === "available";
  const indexStatus = useIndexStatus(available ? selectedRoot : null);

  // Same-named projects (clones, say) are told apart by their folder.
  const sharedNames = useMemo(() => {
    const counts = new Map<string, number>();
    for (const project of options) {
      counts.set(project.name, (counts.get(project.name) ?? 0) + 1);
    }
    return new Set([...counts].filter(([, count]) => count > 1).map(([name]) => name));
  }, [options]);

  if (health.isLoading || status.isLoading || version.isLoading) {
    return <LoadingState label="Loading dashboard" />;
  }

  if (health.isError) {
    return <ApiErrorState error={health.error} />;
  }

  return (
    <section className="animate-fade-in space-y-6">
      <PageHeader
        title="Dashboard"
        description="Workspace status and repository statistics."
        actions={
          selected ? (
            <div className="flex items-center gap-2">
              <Label htmlFor="dashboard-project">Project</Label>
              <Select
                id="dashboard-project"
                className="w-64"
                value={selected.root_directory}
                onChange={(event) =>
                  setChosenKey(projectKey(event.target.value))
                }
              >
                {options.map((project) => (
                  <ProjectOption
                    key={projectKey(project.root_directory)}
                    project={project}
                    withFolder={sharedNames.has(project.name)}
                  />
                ))}
              </Select>
            </div>
          ) : null
        }
      />
      <KeyValueList
        items={[
          { label: "Backend", value: health.data?.status ?? "unknown" },
          { label: "Provider", value: status.data?.provider_connectivity ?? "unknown" },
          {
            label: "Active model",
            value: activeModel.data?.active_model ?? status.data?.active_model ?? "none",
          },
          {
            label: "Installed models",
            value: models.data
              ? models.data.models.map((model) => model.name).join(", ") || "None reported"
              : "unknown",
          },
          { label: "Version", value: version.data?.application_version ?? "unknown" },
          ...(selectedRoot
            ? [
                {
                  label: "Root",
                  value: <span className="break-anywhere font-mono text-xs">{selectedRoot}</span>,
                },
              ]
            : []),
          ...(available
            ? [
                {
                  label: "Index state",
                  value: indexStatus.data
                    ? indexingLabel(indexStatus.data)
                    : (status.data?.indexing_state ?? "unknown"),
                },
              ]
            : []),
        ]}
      />
      {selected ? (
        <SelectedProject project={selected} />
      ) : (
        <EmptyState
          title="Open a project to see its statistics"
          action={<OpenProjectsLink />}
        />
      )}
    </section>
  );
}

function OpenProjectsLink() {
  return (
    <Link
      to="/projects"
      className="text-sm text-accent underline underline-offset-2 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-focus"
    >
      Open projects
    </Link>
  );
}

function ProjectOption({ project, withFolder }: { project: ProjectInfo; withFolder: boolean }) {
  const availability = useProjectAvailability(project.root_directory);
  const name = withFolder ? `${project.name} — ${project.root_directory}` : project.name;
  return (
    <option value={project.root_directory} title={project.root_directory}>
      {availability === "missing" ? `${name} (missing)` : name}
    </option>
  );
}

function SelectedProject({ project }: { project: ProjectInfo }) {
  const root = project.root_directory;
  const availability = useProjectAvailability(root);
  const info = useProjectInfo(root);
  const remove = useRecentProjectsStore((state) => state.remove);
  const isActive = useProjectStore(
    (state) =>
      state.activeProject !== null &&
      projectKey(state.activeProject.root_directory) === projectKey(root),
  );
  const clearActiveProject = useProjectStore((state) => state.clearActiveProject);

  if (availability === "missing") {
    // The active project is always listed, so removing it from the recents
    // alone would change nothing: it is closed as well.
    return (
      <EmptyState
        title="This folder no longer exists"
        description={root}
        action={
          <div className="flex items-center gap-3">
            <Button
              variant="secondary"
              size="sm"
              onClick={() => {
                remove(root);
                if (isActive) clearActiveProject();
              }}
            >
              {isActive ? "Remove and close" : "Remove from recent"}
            </Button>
            <OpenProjectsLink />
          </div>
        }
      />
    );
  }

  if (availability === "unknown") {
    if (info.isError) {
      return (
        <div className="space-y-3">
          <ApiErrorState error={info.error} />
          <div className="flex justify-center">
            <Button variant="secondary" size="sm" onClick={() => void info.refetch()}>
              Retry
            </Button>
          </div>
        </div>
      );
    }
    return <LoadingState label="Checking project" />;
  }

  // Keyed, so a rescan still running for the previous project is not shown here.
  return <Statistics key={projectKey(root)} root={root} />;
}

function Statistics({ root }: { root: string }) {
  // Only rendered once the folder is known to exist, so nothing missing is scanned.
  const repository = useRepositoryIndex(root);
  const rescan = useRescanRepository();
  const rescanning = useIsRescanning(root);
  const openFile = useUiStore((state) => state.openFile);

  const stats = useMemo(
    () => repositoryStats(repository.data?.entries ?? []),
    [repository.data],
  );

  return (
    <>
      <Panel
        title="Statistics"
        actions={
          <Button
            variant="secondary"
            size="sm"
            disabled={rescanning}
            onClick={() => rescan.mutate(root)}
          >
            Rescan
          </Button>
        }
      >
        {repository.isLoading || rescanning ? (
          <LoadingState label="Scanning repository" />
        ) : null}
        {repository.isError ? <ApiErrorState error={repository.error} /> : null}
        {rescan.isError ? <ApiErrorState error={rescan.error} /> : null}
        {repository.data ? (
          <div className="space-y-4">
            <KeyValueList
              items={[
                { label: "Files", value: stats.files.toLocaleString() },
                { label: "Text files", value: stats.textFiles.toLocaleString() },
                {
                  label: "Directories",
                  value: repository.data.summary.directories.toLocaleString(),
                },
                {
                  label: "Size",
                  value: formatBytes(repository.data.summary.total_size_bytes),
                },
              ]}
            />
            {stats.languages.length ? (
              <Table>
                <THead>
                  <Tr>
                    <Th>Language</Th>
                    <Th className="text-right">Files</Th>
                    <Th className="text-right">Size</Th>
                  </Tr>
                </THead>
                <TBody>
                  {stats.languages.map((language) => (
                    <Tr key={language.language}>
                      <Td>{language.language}</Td>
                      <Td numeric>{language.files.toLocaleString()}</Td>
                      <Td numeric>{formatBytes(language.bytes)}</Td>
                    </Tr>
                  ))}
                </TBody>
              </Table>
            ) : (
              <p className="text-sm text-muted-foreground">No language metadata reported.</p>
            )}
          </div>
        ) : null}
      </Panel>
      {repository.data ? (
        <>
          <Panel title="Largest files">
            <FileTable
              entries={stats.largest}
              column="Size"
              cell={(entry) => formatBytes(entry.size_bytes ?? 0)}
              onOpen={(entry) =>
                openFile({ rootDirectory: root, path: entry.relative_path, line: null })
              }
            />
          </Panel>
          <Panel title="Recently changed files">
            <FileTable
              entries={stats.recent}
              column="Modified"
              cell={(entry) => formatDate(entry.modified_at)}
              onOpen={(entry) =>
                openFile({ rootDirectory: root, path: entry.relative_path, line: null })
              }
            />
          </Panel>
        </>
      ) : null}
    </>
  );
}

type FileTableProps = {
  entries: RepositoryEntry[];
  column: string;
  cell: (entry: RepositoryEntry) => string;
  onOpen: (entry: RepositoryEntry) => void;
};

function FileTable({ entries, column, cell, onOpen }: FileTableProps) {
  if (!entries.length) {
    return <p className="text-sm text-muted-foreground">No files reported.</p>;
  }
  return (
    <Table>
      <THead>
        <Tr>
          <Th>File</Th>
          <Th className="text-right">{column}</Th>
        </Tr>
      </THead>
      <TBody>
        {entries.map((entry) => (
          <Tr key={entry.relative_path}>
            <Td className="min-w-0">
              <button
                type="button"
                className="break-anywhere text-left font-mono text-xs hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-focus"
                onClick={() => onOpen(entry)}
              >
                {entry.relative_path}
              </button>
            </Td>
            <Td numeric className="whitespace-nowrap text-muted-foreground">
              {cell(entry)}
            </Td>
          </Tr>
        ))}
      </TBody>
    </Table>
  );
}
