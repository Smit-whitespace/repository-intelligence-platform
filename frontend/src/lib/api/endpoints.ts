import type {
  ActiveModelResponse,
  EditProposal,
  EffectiveModelsResponse,
  EvalRunsResponse,
  FileContent,
  FileGraph,
  FreshnessResult,
  HealthResponse,
  McpConnection,
  ModelConfigurationView,
  ModelsResponse,
  OpenProjectRequest,
  OpenProjectResponse,
  PlanEditRequest,
  ProjectInfo,
  ProposalListResponse,
  RepositoryIndex,
  SystemStatus,
  SystemVersion,
  UpdateModelRequest,
  ValidationConfig,
  ValidationReport,
} from "@/types/api";
import { request } from "./httpClient";

function pathWithQuery(path: string, params: Record<string, string>) {
  return `${path}?${new URLSearchParams(params).toString()}`;
}

export const api = {
  health: () => request<HealthResponse>("/health"),
  systemStatus: () => request<SystemStatus>("/system/status"),
  systemVersion: () => request<SystemVersion>("/system/version"),
  evalRuns: () => request<EvalRunsResponse>("/system/eval-runs"),
  mcpConnection: (rootDirectory: string) =>
    request<McpConnection>(
      pathWithQuery("/system/mcp-connection", { root_directory: rootDirectory }),
    ),
  models: () => request<ModelsResponse>("/models"),
  activeModel: () => request<ActiveModelResponse>("/settings/model"),
  effectiveModels: () => request<EffectiveModelsResponse>("/models/effective"),
  modelConfiguration: () =>
    request<ModelConfigurationView>("/models/configuration"),
  proposals: (rootDirectory: string) =>
    request<ProposalListResponse>(
      pathWithQuery("/editing/proposals", { root_directory: rootDirectory }),
    ),
  planProposal: (body: PlanEditRequest) =>
    request<EditProposal>("/editing/proposals/plan", {
      method: "POST",
      body,
    }),
  proposalAction: (
    rootDirectory: string,
    proposalId: string,
    action: "apply" | "reject" | "rollback",
    validateAfter = true,
  ) =>
    request<EditProposal>(`/editing/proposals/${proposalId}/${action}`, {
      method: "POST",
      body: {
        repository_root: rootDirectory,
        ...(action === "apply" ? { validate_after: validateAfter } : {}),
      },
    }),
  validationConfig: (rootDirectory: string) =>
    request<ValidationConfig>(
      pathWithQuery("/editing/validation", { root_directory: rootDirectory }),
    ),
  saveValidationConfig: (rootDirectory: string, config: ValidationConfig) =>
    request<ValidationConfig>("/editing/validation", {
      method: "PUT",
      body: { repository_root: rootDirectory, config },
    }),
  runValidation: (rootDirectory: string) =>
    request<ValidationReport>("/editing/validation/run", {
      method: "POST",
      body: { repository_root: rootDirectory },
    }),
  updateActiveModel: (body: UpdateModelRequest) =>
    request<ActiveModelResponse>("/settings/model", {
      method: "PUT",
      body,
    }),
  openProject: (body: OpenProjectRequest) =>
    request<OpenProjectResponse>("/projects/open", {
      method: "POST",
      body,
    }),
  projectInfo: (rootDirectory: string) =>
    request<ProjectInfo>(
      pathWithQuery("/projects/info", {
        root_directory: rootDirectory,
      }),
    ),
  indexStatus: (rootDirectory: string) =>
    request<FreshnessResult>(
      pathWithQuery("/workspace/index-status", {
        root_directory: rootDirectory,
      }),
    ),
  repositoryIndex: (rootDirectory: string, options: { refresh?: boolean } = {}) =>
    request<RepositoryIndex>(
      pathWithQuery("/repository/index", {
        root_directory: rootDirectory,
        ...(options.refresh ? { refresh: "true" } : {}),
      }),
    ),
  readFile: (rootDirectory: string, path: string, startLine: number, endLine: number) =>
    request<FileContent>(
      pathWithQuery("/workspace/file", {
        root_directory: rootDirectory,
        path,
        start_line: String(startLine),
        end_line: String(endLine),
      }),
    ),
  fileGraph: (rootDirectory: string, path: string, name: string | null) =>
    request<FileGraph>(
      pathWithQuery("/workspace/graph", {
        root_directory: rootDirectory,
        path,
        ...(name !== null ? { name } : {}),
      }),
    ),
};
