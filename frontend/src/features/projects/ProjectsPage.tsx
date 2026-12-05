import { zodResolver } from "@hookform/resolvers/zod";
import { FolderOpen, RefreshCw, X } from "lucide-react";
import { useForm } from "react-hook-form";
import { toast } from "sonner";
import { z } from "zod";
import { ApiErrorState } from "@/components/common/ApiErrorState";
import { EmptyState } from "@/components/common/EmptyState";
import { LoadingState } from "@/components/common/LoadingState";
import { Badge } from "@/components/ui/Badge";
import { Button } from "@/components/ui/Button";
import { Input, Label } from "@/components/ui/Field";
import { KeyValueList } from "@/components/ui/KeyValueList";
import { PageHeader } from "@/components/ui/PageHeader";
import { Panel } from "@/components/ui/Panel";
import { Table, TBody, Td, Th, THead, Tr } from "@/components/ui/Table";
import { api } from "@/lib/api/endpoints";
import {
  queryKeys,
  useOpenProject,
  useProjectAvailability,
  useProjectInfo,
} from "@/lib/api/queries";
import { queryClient } from "@/lib/api/queryClient";
import { formatDate } from "@/lib/utils/format";
import { useProjectStore } from "@/stores/projectStore";
import {
  openRecentProject,
  projectKey,
  useRecentProjectsStore,
  type RecentProject,
} from "@/stores/recentProjectsStore";

const projectSchema = z.object({
  rootDirectory: z.string().min(1, "Project root is required."),
});

type ProjectForm = z.infer<typeof projectSchema>;

export function ProjectsPage() {
  const activeProject = useProjectStore((state) => state.activeProject);
  const setActiveProject = useProjectStore((state) => state.setActiveProject);
  const remember = useRecentProjectsStore((state) => state.remember);
  const recentProjects = useRecentProjectsStore((state) => state.projects);
  const clearActiveProject = useProjectStore((state) => state.clearActiveProject);
  const openProject = useOpenProject();
  const projectInfo = useProjectInfo(activeProject?.root_directory ?? null);
  const {
    formState: { errors },
    handleSubmit,
    register,
  } = useForm<ProjectForm>({
    resolver: zodResolver(projectSchema),
    defaultValues: {
      rootDirectory: activeProject?.root_directory ?? "",
    },
  });

  const onSubmit = handleSubmit(async (values) => {
    const opened = await openProject.mutateAsync({
      root_directory: values.rootDirectory,
    });
    const project = await api.projectInfo(opened.root_directory);

    setActiveProject(project);
    remember(project);
    queryClient.setQueryData(queryKeys.projectInfo(project.root_directory), project);
    void queryClient.invalidateQueries({
      queryKey: queryKeys.repositoryIndex(project.root_directory),
    });
    // Opening (re)indexes the project, so its index state has changed.
    void queryClient.invalidateQueries({
      queryKey: queryKeys.indexStatus(project.root_directory),
    });
    toast.success("Project opened");
  });

  return (
    <section className="animate-fade-in space-y-6">
      <PageHeader
        title="Projects"
        description="Open a project directory to enable repository-aware features."
      />
      <Panel title="Open a folder">
        <form
          onSubmit={(event) => {
            void onSubmit(event);
          }}
        >
          <Label htmlFor="rootDirectory">Project root directory</Label>
          <div className="mt-2 flex flex-col gap-3 md:flex-row">
            <Input
              id="rootDirectory"
              placeholder="/home/user/projects/my-project"
              className="min-w-0 flex-1 font-mono"
              {...register("rootDirectory")}
            />
            <Button type="submit" disabled={openProject.isPending}>
              {openProject.isPending ? (
                <RefreshCw className="h-4 w-4 animate-spin" aria-hidden="true" />
              ) : (
                <FolderOpen className="h-4 w-4" aria-hidden="true" />
              )}
              Open project
            </Button>
          </div>
          {errors.rootDirectory ? (
            <p className="mt-2 text-sm text-danger">{errors.rootDirectory.message}</p>
          ) : null}
          {openProject.isError ? (
            <div className="mt-4">
              <ApiErrorState error={openProject.error} />
            </div>
          ) : null}
        </form>
      </Panel>
      <Panel title="Recent projects">
        {recentProjects.length > 0 ? (
          <Table>
            <THead>
              <Tr>
                <Th>Project</Th>
                <Th>Availability</Th>
                <Th>
                  <span className="sr-only">Actions</span>
                </Th>
              </Tr>
            </THead>
            <TBody>
              {recentProjects.map((project) => (
                <RecentProjectRow
                  key={projectKey(project.root_directory)}
                  project={project}
                />
              ))}
            </TBody>
          </Table>
        ) : (
          <EmptyState
            title="No recent projects"
            description="Projects you open appear here for quick access."
          />
        )}
      </Panel>
      {activeProject ? (
        <Panel
          title="Active project"
          actions={
            <Button
              variant="secondary"
              size="sm"
              onClick={() => {
                clearActiveProject();
                toast.info("Active project cleared");
              }}
            >
              <X className="h-3.5 w-3.5" aria-hidden="true" />
              Clear
            </Button>
          }
        >
          {projectInfo.isLoading ? <LoadingState label="Loading project details" /> : null}
          {projectInfo.isError ? <ApiErrorState error={projectInfo.error} /> : null}
          <KeyValueList
            items={[
              { label: "Name", value: projectInfo.data?.name ?? activeProject.name },
              {
                label: "Root",
                value: <span className="font-mono text-xs">{activeProject.root_directory}</span>,
              },
              {
                label: "Storage",
                value: (
                  <span className="font-mono text-xs">
                    {projectInfo.data?.storage_directory ?? activeProject.storage_directory}
                  </span>
                ),
              },
              {
                label: "Created",
                value: formatDate(projectInfo.data?.created_at ?? activeProject.created_at),
              },
            ]}
          />
        </Panel>
      ) : (
        <EmptyState
          title="No project open"
          description="Enter a repository root directory to open or initialize its RIP project metadata."
        />
      )}
    </section>
  );
}

function RecentProjectRow({ project }: { project: RecentProject }) {
  const availability = useProjectAvailability(project.root_directory);
  const remove = useRecentProjectsStore((state) => state.remove);
  const missing = availability === "missing";

  // Name, path and time share the first cell, so the path wraps across the
  // row's free width; beside the code panel, separate columns left it a
  // few characters a line. The buttons wrap below each other when narrow.
  return (
    <Tr>
      <Td>
        <div className="font-medium">{project.name}</div>
        <div
          className="break-anywhere font-mono text-xs text-muted-foreground"
          title={project.root_directory}
        >
          {project.root_directory}
        </div>
        <div className="text-xs text-muted-foreground">
          Opened {formatDate(project.opened_at)}
        </div>
      </Td>
      <Td>
        {availability === "available" ? (
          <Badge tone="success">Available</Badge>
        ) : missing ? (
          <Badge tone="warning">Missing</Badge>
        ) : (
          <Badge>Checking</Badge>
        )}
      </Td>
      <Td>
        <div className="flex flex-wrap justify-end gap-1">
          <Button
            variant="secondary"
            size="sm"
            disabled={missing}
            aria-label={`Open ${project.name}`}
            onClick={() => openRecentProject(project)}
          >
            Open
          </Button>
          <Button
            variant="ghost"
            size="sm"
            aria-label={`Remove ${project.name}`}
            onClick={() => remove(project.root_directory)}
          >
            Remove
          </Button>
        </div>
      </Td>
    </Tr>
  );
}
