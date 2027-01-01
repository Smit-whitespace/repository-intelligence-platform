import { useMutation, useMutationState, useQuery, useQueryClient } from "@tanstack/react-query";
import type { LineWindow } from "@/features/code/fileWindow";
import { useUiStore, type CodeTarget } from "@/stores/uiStore";
import type {
  FreshnessResult,
  OpenProjectRequest,
  PlanEditRequest,
  UpdateModelRequest,
  ValidationConfig,
} from "@/types/api";
import { api } from "./endpoints";
import { ApiError } from "./errors";

export const queryKeys = {
  health: ["backend", "health"] as const,
  systemStatus: ["system", "status"] as const,
  systemVersion: ["system", "version"] as const,
  evalRuns: ["system", "eval-runs"] as const,
  mcpConnection: (rootDirectory: string) =>
    ["system", "mcp-connection", rootDirectory] as const,
  models: ["models"] as const,
  activeModel: ["settings", "model"] as const,
  effectiveModels: ["models", "effective"] as const,
  modelConfiguration: ["models", "configuration"] as const,
  proposals: (rootDirectory: string) =>
    ["editing", "proposals", rootDirectory] as const,
  validationConfig: (rootDirectory: string) =>
    ["editing", "validation", rootDirectory] as const,
  projectInfo: (rootDirectory: string) =>
    ["projects", "info", rootDirectory] as const,
  repositoryIndex: (rootDirectory: string) =>
    ["repository", "index", rootDirectory] as const,
  allIndexStatuses: ["workspace", "index-status"] as const,
  indexStatus: (rootDirectory: string) =>
    ["workspace", "index-status", rootDirectory] as const,
  fileWindow: (rootDirectory: string, path: string, lines: LineWindow) =>
    ["workspace", "file", rootDirectory, path, lines.start, lines.end] as const,
  fileGraph: (rootDirectory: string, path: string, name: string | null) =>
    ["workspace", "graph", rootDirectory, path, name] as const,
};

export function useBackendHealth() {
  return useQuery({
    queryKey: queryKeys.health,
    queryFn: api.health,
  });
}

export function useSystemStatus(options: { enabled?: boolean } = {}) {
  return useQuery({
    queryKey: queryKeys.systemStatus,
    queryFn: api.systemStatus,
    enabled: options.enabled ?? true,
  });
}

export function useSystemVersion() {
  return useQuery({
    queryKey: queryKeys.systemVersion,
    queryFn: api.systemVersion,
  });
}

export function useEvalRuns() {
  return useQuery({
    queryKey: queryKeys.evalRuns,
    queryFn: api.evalRuns,
  });
}

export function useMcpConnection(rootDirectory: string | null) {
  return useQuery({
    queryKey: queryKeys.mcpConnection(rootDirectory ?? ""),
    queryFn: () => api.mcpConnection(rootDirectory as string),
    enabled: rootDirectory !== null,
  });
}

export function useModels() {
  return useQuery({
    queryKey: queryKeys.models,
    queryFn: api.models,
  });
}

export function useActiveModel() {
  return useQuery({
    queryKey: queryKeys.activeModel,
    queryFn: api.activeModel,
  });
}

export function useEffectiveModels() {
  return useQuery({
    queryKey: queryKeys.effectiveModels,
    queryFn: api.effectiveModels,
  });
}

export function useModelConfiguration() {
  return useQuery({
    queryKey: queryKeys.modelConfiguration,
    queryFn: api.modelConfiguration,
  });
}

export function useProposals(rootDirectory: string | null) {
  return useQuery({
    queryKey: queryKeys.proposals(rootDirectory ?? ""),
    queryFn: () => api.proposals(rootDirectory ?? ""),
    enabled: Boolean(rootDirectory),
  });
}

export function usePlanProposal() {
  const queryClient = useQueryClient();

  return useMutation({
    mutationFn: (body: PlanEditRequest) => api.planProposal(body),
    onSuccess: (_proposal, body) => {
      void queryClient.invalidateQueries({
        queryKey: queryKeys.proposals(body.repository_root),
      });
    },
  });
}

export function useProposalAction(rootDirectory: string) {
  const queryClient = useQueryClient();

  return useMutation({
    mutationFn: ({
      proposalId,
      action,
      validateAfter,
    }: {
      proposalId: string;
      action: "apply" | "reject" | "rollback";
      validateAfter?: boolean;
    }) => api.proposalAction(rootDirectory, proposalId, action, validateAfter),
    onSuccess: (proposal, { action }) => {
      // Apply and rollback write files; a file open in the code panel shows them afresh.
      if (action !== "reject") {
        useUiStore.getState().reloadIfShown(
          rootDirectory,
          proposal.files.map((file) => file.path),
        );
      }
    },
    onSettled: () => {
      void queryClient.invalidateQueries({
        queryKey: queryKeys.proposals(rootDirectory),
      });
    },
  });
}

export function useValidationConfig(rootDirectory: string | null) {
  return useQuery({
    queryKey: queryKeys.validationConfig(rootDirectory ?? ""),
    queryFn: () => api.validationConfig(rootDirectory ?? ""),
    enabled: Boolean(rootDirectory),
  });
}

export function useSaveValidationConfig(rootDirectory: string) {
  const queryClient = useQueryClient();

  return useMutation({
    mutationFn: (config: ValidationConfig) =>
      api.saveValidationConfig(rootDirectory, config),
    onSuccess: () => {
      void queryClient.invalidateQueries({
        queryKey: queryKeys.validationConfig(rootDirectory),
      });
    },
  });
}

export function useRunValidation(rootDirectory: string) {
  return useMutation({
    mutationFn: () => api.runValidation(rootDirectory),
  });
}

export function useUpdateActiveModel() {
  const queryClient = useQueryClient();

  return useMutation({
    mutationFn: (body: UpdateModelRequest) => api.updateActiveModel(body),
    onSuccess: () => {
      void queryClient.invalidateQueries({
        queryKey: queryKeys.activeModel,
      });
      void queryClient.invalidateQueries({
        queryKey: queryKeys.systemStatus,
      });
      void queryClient.invalidateQueries({
        queryKey: queryKeys.effectiveModels,
      });
      void queryClient.invalidateQueries({
        queryKey: queryKeys.modelConfiguration,
      });
      // A different embedding model can make an index incompatible.
      void queryClient.invalidateQueries({
        queryKey: queryKeys.allIndexStatuses,
      });
    },
  });
}

export function useOpenProject() {
  return useMutation({
    mutationFn: (body: OpenProjectRequest) => api.openProject(body),
  });
}

export function useProjectInfo(rootDirectory: string | null) {
  return useQuery({
    queryKey: queryKeys.projectInfo(rootDirectory ?? ""),
    queryFn: () => api.projectInfo(rootDirectory ?? ""),
    enabled: Boolean(rootDirectory),
    // A 404 means the folder is gone; retrying will not bring it back.
    retry: (failureCount, error) =>
      !(error instanceof ApiError && error.status === 404) && failureCount < 1,
  });
}

export type ProjectAvailability = "available" | "missing" | "unknown";

export function useProjectAvailability(rootDirectory: string | null): ProjectAvailability {
  const { data, error } = useProjectInfo(rootDirectory);
  // Not-found first: a failed refetch keeps the stale data.
  if (error instanceof ApiError && error.status === 404) return "missing";
  if (data) return "available";
  return "unknown";
}

/**
 * Forces a rescan of a folder (the mutation's variable) and replaces that
 * folder's cached statistics with the result. The folder travels with the
 * mutation, not in a closure: a rescan still running when the screen moves
 * to another project must land in the project it scanned.
 */
export function useRescanRepository() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationKey: RESCAN_MUTATION_KEY,
    mutationFn: (rootDirectory: string) =>
      api.repositoryIndex(rootDirectory, { refresh: true }),
    onSuccess: (index, rootDirectory) => {
      queryClient.setQueryData(queryKeys.repositoryIndex(rootDirectory), index);
    },
  });
}

const RESCAN_MUTATION_KEY = ["repository", "rescan"] as const;

/**
 * Whether a rescan of this folder is running. Read from the mutation cache,
 * not from one `useRescanRepository`, so a screen that comes back to the
 * folder while its rescan runs still shows it.
 */
export function useIsRescanning(rootDirectory: string): boolean {
  const pending = useMutationState({
    filters: { mutationKey: RESCAN_MUTATION_KEY, status: "pending" },
    select: (mutation) => mutation.state.variables,
  });
  return pending.includes(rootDirectory);
}

export function useRepositoryIndex(rootDirectory: string | null) {
  return useQuery({
    queryKey: queryKeys.repositoryIndex(rootDirectory ?? ""),
    queryFn: () => api.repositoryIndex(rootDirectory ?? ""),
    enabled: Boolean(rootDirectory),
  });
}

/** How often the index status is re-read while this process updates it. */
export const INDEX_STATUS_POLL_MS = 3_000;

export function indexStatusRefetchInterval(
  result: FreshnessResult | undefined,
): number | false {
  return result?.state === "updating" ? INDEX_STATUS_POLL_MS : false;
}

export function useIndexStatus(rootDirectory: string | null) {
  return useQuery({
    queryKey: queryKeys.indexStatus(rootDirectory ?? ""),
    queryFn: () => api.indexStatus(rootDirectory ?? ""),
    enabled: Boolean(rootDirectory),
    // The state changes behind the app's back (a background update, an
    // edit on disk), so it is never served from the cache as fresh.
    staleTime: 0,
    refetchInterval: (query) => indexStatusRefetchInterval(query.state.data),
  });
}

/** One more try, unless the backend refused the request: it would again. */
function retryServerErrorOnce(failureCount: number, error: Error): boolean {
  return !(error instanceof ApiError && error.status < 500) && failureCount < 1;
}

/**
 * One window of a file's lines for the code panel; idle while `target` is
 * null. Never cached: the file may have changed on disk (an applied edit,
 * another editor) since it was last shown, so every view reads it afresh.
 */
export function useFileWindow(target: CodeTarget | null, lines: LineWindow) {
  const rootDirectory = target?.rootDirectory ?? "";
  const path = target?.path ?? "";
  return useQuery({
    queryKey: queryKeys.fileWindow(rootDirectory, path, lines),
    queryFn: () => api.readFile(rootDirectory, path, lines.start, lines.end),
    enabled: target !== null,
    staleTime: 0,
    gcTime: 0,
    // A refetch of lines already shown would not replace them.
    refetchOnWindowFocus: false,
    refetchOnReconnect: false,
    // A file that is not text, too large or gone stays so on a retry.
    retry: retryServerErrorOnce,
  });
}

/** How often the graph is asked for again while the backend reads the project. */
export const FILE_GRAPH_POLL_MS = 2_000;

/**
 * What uses a file, or one `name` of it, and what it uses; idle while
 * `target` is null. Never cached, as the files may have changed on disk. It
 * asks again while the backend still reads the project, until an error.
 */
export function useFileGraph(target: CodeTarget | null, name: string | null) {
  const rootDirectory = target?.rootDirectory ?? "";
  const path = target?.path ?? "";
  return useQuery({
    queryKey: queryKeys.fileGraph(rootDirectory, path, name),
    queryFn: () => api.fileGraph(rootDirectory, path, name),
    enabled: target !== null,
    staleTime: 0,
    gcTime: 0,
    retry: retryServerErrorOnce,
    refetchInterval: ({ state }) =>
      state.status === "success" && state.data?.reading ? FILE_GRAPH_POLL_MS : false,
  });
}
