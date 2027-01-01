export type HealthResponse = {
  status: string;
  application: string;
  version: string;
};

export type SystemStatus = {
  backend_health: string;
  provider_connectivity: string;
  active_provider: string;
  active_model: string;
  project_status: string;
  repository_status: string;
  indexing_state: string;
};

export type SystemVersion = {
  application_name: string;
  application_version: string;
  api_version: string;
  backend_version: string;
};

export type EvalRun = {
  kind: "retrieval" | "answers" | "review" | "citations";
  finished_at: string;
  set: string | null;
  model: string | null;
  summary: Record<string, number>;
  file: string;
};

export type EvalRunsResponse = {
  runs: EvalRun[];
  directory: string;
};

export type McpConnection = {
  python: string;
  backend_directory: string;
  root_directory: string;
  claude_command: string;
  mcp_json: string;
};

export type ModelInfo = {
  provider: string;
  name: string;
};

export type ModelsResponse = {
  models: ModelInfo[];
};

export type ActiveModelResponse = {
  active_provider: string;
  active_model: string;
};

export type UpdateModelRequest = {
  model: string;
};

export type ModelSource = "task" | "capability" | "primary" | "embedding";

export type EffectiveModel = {
  operation: string;
  provider: string;
  provider_type: string;
  model: string;
  source: ModelSource;
  think?: boolean | null;
};

export type EffectiveModelsResponse = {
  models: EffectiveModel[];
};

export type ModelConfigurationView = {
  path: string;
  /** The path with the home folder written as ~, for showing on screen. */
  display_path?: string;
  saved: boolean;
  api_keys_present: Record<string, boolean>;
};

export type OpenProjectRequest = {
  root_directory: string;
};

export type OpenProjectResponse = {
  project: string;
  root_directory: string;
};

export type ProjectInfo = {
  name: string;
  root_directory: string;
  storage_directory: string;
  created_at: string;
};

/** A file at one end of a use, and the lines and names found there. */
export type GraphPlace = {
  /** Repository-relative POSIX path. */
  path: string;
  lines: number[];
  /** Empty: imported, with no definition known to be used. */
  names: string[];
  is_test: boolean;
};

/** What uses a file, or one name of it, and what it uses, from `GET /workspace/graph`. */
export type FileGraph = {
  path: string;
  /** The function or class asked about; null for the whole file. */
  name: string | null;
  /** Null when the graph does not cover the file's language. */
  language: string | null;
  definitions: string[];
  /** At most 200 places, as in `uses`; `truncated` says when there are more. */
  used_by: GraphPlace[];
  uses: GraphPlace[];
  /** The decorator through which a framework calls it, such as `@router.post`. */
  called_by: string | null;
  partly_read: boolean;
  /** False when files of the project are missing from the graph, also if `reading` is over. */
  complete: boolean;
  /** True while RIP still reads the project, so that asking again can give more. */
  reading: boolean;
  /** The files were read again too slowly, or that failed: this answer is from before. */
  outdated: boolean;
  files_missing: number;
  truncated: boolean;
  /** Says that the lists may be incomplete; shown with every list. */
  note: string;
  /** Files and imports that could not be followed, at most 20. */
  not_read: string[];
};

/** A line range of one text file, from `GET /workspace/file`. */
export type FileContent = {
  /** Repository-relative POSIX path. */
  path: string;
  start_line: number;
  /** Last returned line, inclusive; less than start_line when the range is empty. */
  end_line: number;
  total_lines: number;
  /** The returned lines, each with its original line ending. */
  content: string;
  /** True when the 2,000-line cap cut the requested range short. */
  truncated: boolean;
  next_start_line: number | null;
};

export type RepositorySummary = {
  files: number;
  directories: number;
  total_size_bytes: number;
};

export type RepositoryEntry = {
  name: string;
  relative_path: string;
  is_directory: boolean;
  size_bytes: number | null;
  modified_at: string | null;
  language: string | null;
  sha256: string | null;
  is_text_file: boolean | null;
  mime_type: string | null;
};

export type FreshnessState =
  | "up_to_date"
  | "updated"
  | "partial"
  | "busy"
  | "updating"
  | "off"
  | "not_indexed"
  | "incompatible"
  | "stale"
  | "failed";

export type FreshnessResult = {
  state: FreshnessState;
  changed_files: number;
  added_files: number;
  removed_files: number;
  updated_files: number;
  pending_files: number;
  seconds: number;
  note: string | null;
};

export type RepositoryIndex = {
  summary: RepositorySummary;
  entries: RepositoryEntry[];
};

export type ProposalStatus = "pending" | "applied" | "rejected" | "rolled_back";

export type ProposedFile = {
  path: string;
  change: "create" | "modify";
  added_lines: number;
  removed_lines: number;
  diff: string;
};

export type ValidationCommand = {
  name: string;
  argv: string[];
  timeout_seconds?: number;
};

export type ValidationConfig = {
  commands: ValidationCommand[];
  /** False when the commands came with the repository and are unapproved. */
  trusted?: boolean;
};

export type CommandResult = {
  name: string;
  argv: string[];
  passed: boolean;
  exit_code: number | null;
  timed_out: boolean;
  duration_ms: number;
  output: string;
};

export type ValidationReport = {
  ran: boolean;
  passed: boolean;
  results: CommandResult[];
};

export type EditProposal = {
  proposal_id: string;
  created_at: string;
  updated_at: string;
  status: ProposalStatus;
  source: "client" | "agent" | "planner";
  description: string;
  model: string | null;
  notes: string | null;
  files: ProposedFile[];
  diff: string;
  snapshot_id: string | null;
  validation: ValidationReport | null;
};

export type ProposalListResponse = {
  proposals: EditProposal[];
};

export type PlanEditRequest = {
  repository_root: string;
  instruction: string;
  files: string[];
};

export type UnverifiedReason = "missing" | "too_broad" | "stale" | "unknown";

/** One claim sentence of an answer; mirrors `Claim` in backend/app/citations/models.py. */
export type Claim = {
  text: string;
  status: "cited" | "unverified";
  reason: UnverifiedReason | null;
  labels: string[];
};

/** What a label of an answer points at, and whether the lines still match the file. */
export type CitedExcerpt = {
  path: string | null;
  start_line: number | null;
  end_line: number | null;
  status: "valid" | "stale" | "unknown";
};

/** Lines of one file the model was given, cited or not. */
export type ShownRange = {
  path: string;
  start_line: number;
  end_line: number;
};

/** The payload of the chat stream's `citations` event. */
export type AnswerCitations = {
  claims: Claim[];
  excerpts: Record<string, CitedExcerpt>;
  shown: ShownRange[];
};

/** One pattern finding of the review; mirrors the `checks` event of `/review/staged/stream`. */
export type ReviewFinding = {
  check_id: string;
  path: string;
  line: number | null;
  /** `current` is a staged line that the change did not touch. */
  side: "added" | "removed" | "current" | "file";
  message: string;
  informational: boolean;
  accepted: boolean;
  self_accepted: boolean;
  reason: string | null;
  blocks: boolean;
  /** True where masking changed `path`, so it must not be opened. Older servers omit it. */
  path_hidden?: boolean;
};

/** The pattern report: the first event of a review, valid whatever happens next. */
export type ReviewChecks = {
  findings: ReviewFinding[];
  checked_files: number;
  changed_lines: number;
  not_checked: Record<string, number>;
  /** The part of `not_checked` that no check reads, not even the one for keys. */
  not_read: Record<string, number>;
  generated: string[];
  long_lines: { path: string; line: number }[];
  long_lines_skipped: number;
  /** How many files checked for keys only are test files, where only quoted or assigned values are checked. */
  keys_only_tests: number;
  /** Files, or `path:line` for a long line, that only the import rules and the key check looked at. */
  import_rules_and_keys: string[];
  /** Files that only the import rules looked at. */
  import_rules_only: string[];
  /** Checks that could not finish; `reason` never quotes the staged code. */
  not_run: { check: string; reason: string }[];
  /** Imports the import rules could not follow, and files they could not read (`line` is null). */
  not_followed: { path: string; line: number | null; what: string }[];
  seconds: number;
};

/** A place that a change may have broken. */
export type ImpactPlace = {
  path: string;
  /** True where masking changed `path`, so it must not be opened. */
  path_hidden: boolean;
  line: number;
  /** The definition around the line; empty at the top level. */
  inside: string;
  note: string | null;
  /** The line is the import of a removed name; the file has `more_uses` more. */
  is_import: boolean;
  more_uses: number;
};

/** One changed definition and the places that use it. */
export type ImpactItem = {
  path: string;
  name: string;
  what: string;
  places: ImpactPlace[];
  more: number;
  already_updated: number;
  through: string | null;
  called_by: string | null;
};

/** What a staged change may have broken, as `rip review --staged --impact --json` gives it. */
export type ImpactData = {
  /** Removed but still used, or called differently now: each place is one to check. */
  items: ImpactItem[];
  /** Definitions that changed inside only. */
  others: ImpactItem[];
  other_places: number;
  tests: string[];
  not_followed: { path: string; line: number }[];
  partly_read: string[];
  /** How many files there was no time for. */
  missing: number;
  untracked: number;
  not_read: string[];
  not_compared: string[];
  /** Why no use was looked for at all, if so. */
  not_looked_for: string | null;
  changed_aliases: string[];
  /** The sentence that ends every list of uses. */
  may_be_incomplete: string;
};

/** The `impact` event of a review: the data, or why there is none. */
export type ReviewImpact = ImpactData | { error: string };

export type ReviewProgress = { phase: "reading" | "checking"; number: number; total: number };

/** The staged lines a sentence of the opinion points at; `path` is null where masking would change it. */
export type ReviewExcerpt = {
  label: string;
  path: string | null;
  start_line: number | null;
  end_line: number | null;
  removed_start: number | null;
  removed_end: number | null;
  text: string;
};

export type OpinionLine = {
  text: string;
  labels: string[];
  status: "cited" | "unverified";
  reason: UnverifiedReason | null;
};

export type OpinionProblem = OpinionLine & {
  fails_when: string;
  second_look: "confirmed" | "rejected" | "not checked again";
  explanation: string;
};

export type ReviewOpinion = {
  model: string;
  runs_on: string;
  changes: OpinionLine[];
  problems: OpinionProblem[];
  excerpts: Record<string, ReviewExcerpt>;
  files: string[];
  left_out: { path: string; reason: string }[];
  seconds: number;
  changed_in_working_copy: string[];
};
