# API Reference

> **Status:** Complete
> **Sprint Introduced:** Sprint 4
> **Last Updated:** Sprint 18
> **Reading Time:** 5 minutes
> **Audience:** Backend and frontend contributors
> **Prerequisites:** [Architecture Overview](../architecture/system-overview.md)

---

## Executive Summary

The backend exposes a REST API through FastAPI. All endpoints are versioned under `/api/v1/` (via router prefix). The API is documented interactively via Swagger at `/docs` when the server is running.

**Authentication.** Every endpoint except `GET /api/v1/health` and `POST /api/v1/auth/sign-in` needs `Authorization: Bearer <token>`, with the token from `~/.rip/api.token` (created the first time the backend starts). The backend prints a sign-in link for the RIP app at startup; it carries a single-use code (valid once, for ten minutes) that the app exchanges at `POST /api/v1/auth/sign-in` (`{"code": "…", "verifier": "…"}` → `{"token": "…"}`; the verifier is a random value of at least 16 characters, and only the same verifier can use a code again). In Swagger, use **Authorize** and paste the token. See [ADR-0020](../adr/adr-0020-local-api-token.md).

```powershell
$token = Get-Content "$HOME\.rip\api.token"
Invoke-RestMethod http://localhost:8000/api/v1/system/version -Headers @{ Authorization = "Bearer $token" }
```

---

## Health

| Method | Path | Operation ID | Description |
|--------|------|-------------|-------------|
| GET | `/health` | `getHealth` | Backend health status + version |

**Response:** `HealthResponse` — `status`, `application`, `version`

---

## Projects

| Method | Path | Operation ID | Description |
|--------|------|-------------|-------------|
| POST | `/projects/open` | `openProject` | Open and initialize a project |
| GET | `/projects/info` | `getProjectInfo` | Get project metadata |

### POST /projects/open

Initiates the full project initialization pipeline (validate → persist → scan → index).

**Request:** `OpenProjectRequest` — `root_directory: Path`

**Response:** `OpenProjectResponse` — `project: str`, `root_directory: Path`, `indexing_diagnostics` (optional; present when a full index ran)

**See:** [Project Management Architecture](../architecture/backend/project-management.md), ADR-0009, ADR-0013

### GET /projects/info

**Query:** `root_directory: Path`

**Response:** `ProjectInfoResponse` — `name`, `root_directory`, `storage_directory`, `created_at`

---

## Repository

| Method | Path | Operation ID | Description |
|--------|------|-------------|-------------|
| GET | `/repository/index` | `getRepositoryIndex` | Full index (summary + entries) |
| GET | `/repository/scan` | `scanRepository` | Entries only |
| GET | `/repository/summary` | `getRepositorySummary` | Summary only |

**Query:** `root_directory: Path` (all three); `refresh: bool = false` on `/repository/index` and `/repository/summary`.

The scan is cached per resolved root and reused while the tree is unchanged (same paths, sizes and modification times). `refresh=true` rescans anyway, e.g. the Dashboard's "Rescan" (`GET /repository/index?root_directory=...&refresh=true`). `/repository/scan` takes no `refresh` and follows the same cache.

**See:** [Repository Architecture](../architecture/backend/repository.md)

---

## Chat

| Method | Path | Operation ID | Description |
|--------|------|-------------|-------------|
| POST | `/chat` | `chat` | Generate repository-aware response |
| GET | `/chat/stream` | `streamChat` | Stream repository-aware response (SSE) |

### POST /chat

**Request:** `ChatRequest` — `query: str`, `root_directory: str | None` (optional; scopes retrieval to the opened project)

**Response:** `ChatResponse` — `content: str`, `index: FreshnessResult | null`, `citations: AnswerCitations | null`

`content` is the answer as the model wrote it, citation labels such as `[E7]` included. `citations` says how the answer's claims checked out against the files as they are now. A `cited` claim means the cited lines were shown to the model and are still in the file; it does not mean the claim is true. `citations` is `null` when the answer was empty or the check could not run, which is not the same as uncited.

```json
{
  "content": "`ChatService.chat` searches first [E7]. `RetrievalService` caches every query.",
  "index": null,
  "citations": {
    "claims": [
      {
        "text": "`ChatService.chat` searches first [E7].",
        "status": "cited",
        "reason": null,
        "labels": ["E7"]
      },
      {
        "text": "`RetrievalService` caches every query.",
        "status": "unverified",
        "reason": "missing",
        "labels": []
      }
    ],
    "excerpts": {
      "E7": {
        "path": "backend/app/chat/service.py",
        "start_line": 49,
        "end_line": 60,
        "status": "valid"
      }
    },
    "shown": [
      {"path": "backend/app/chat/service.py", "start_line": 40, "end_line": 120}
    ]
  }
}
```

- `claims` are in answer order. Each `text` is an exact piece of `content`, so a client finds it by searching forward; there are no character offsets.
- A claim's `status` is `cited` or `unverified`. An unverified claim has a `reason`: `missing` (no label), `too_broad` (more than three labels), `stale` (the cited lines changed) or `unknown` (only labels the model was not shown).
- `excerpts` holds every label used outside code blocks. Its `status` is `valid`, `stale` or `unknown`; an unknown label has no path or lines.
- `shown` lists every range of the files the model was given, whether or not it cited them.

### GET /chat/stream

**Query:** `query: str`, `root_directory: str | None` (optional)

**Response:** `text/event-stream` — `data: <content>\n\n`

Named events come first (`index-progress`, `index`) and may come in the middle (`error`). After the last text event, one `citations` event carries the same JSON as the `citations` field above:

```
event: citations
data: {"claims": [...], "excerpts": {...}, "shown": [...]}
```

It is left out when the answer was empty or the check could not run, and never arrives if the stream is cut short. The text events carry the labels as the model wrote them; a client turns them into links when `citations` arrives.

> Retrieval is project-scoped: a chat request without `root_directory` (or for a project that has never been indexed) receives no repository context.

**See:** [Chat Architecture](../architecture/backend/chat.md)

---

## Review

| Method | Path | Operation ID | Description |
|--------|------|-------------|-------------|
| GET | `/review/staged/stream` | `streamStagedReview` | Review the staged git changes: pattern report, what the change may have broken, then another model's opinion (SSE) |

### GET /review/staged/stream

**Query:** `root_directory: str` (required): a registered project that is the top folder of its git repository.

**Response:** `text/event-stream` of named events, in this order:

| Event | Data |
|-------|------|
| `checks` | The pattern report as JSON (the `rip review --staged --json` report). Always first, and valid whatever happens next. Each finding also has `path_hidden`, true where masking changed its path, so the page opens nothing for it. |
| `impact` | What the change may have broken: the `impact` data of `rip review --staged --impact --json`, or `{"error": "…"}` with the reason there is none (an error's type only; a staged secret file). Sent before the model is asked, also when there is nothing for it to read. Each place has `path_hidden`, as a finding has. An empty `items` says nothing when `not_looked_for` is set. |
| `progress` | `{"phase": "reading" or "checking", "number": n, "total": n}`, before each request to the model. A part is read (once, or twice if the answer could not be read), then up to six reported problems get a second look ("checking"). |
| `opinion` | The model's opinion, last: `model`, `runs_on`, `changes`, `problems`, `excerpts`, `files`, `left_out`, `seconds`, and `changed_in_working_copy`. |
| `error` | `{"status": 500, "detail": "…"}`: the status and detail the same error would return as an HTTP response. The stream ends; `checks` stays valid. |

```
event: opinion
data: {"model": "qwen3:8b", "runs_on": "this machine", "changes": [{"text": "Before: x was 1. Now: x is 2.", "labels": ["E1"], "status": "cited", "reason": null}], "problems": [{"text": "It breaks the lookup", "labels": ["E1"], "status": "cited", "reason": null, "fails_when": "x is empty", "second_look": "confirmed", "explanation": "It does."}], "excerpts": {"E1": {"label": "E1", "path": "a.py", "start_line": 1, "end_line": 10, "removed_start": null, "removed_end": null, "text": " line1 = 1\n-line5 = 5\n+x = 2"}}, "files": ["a.py"], "left_out": [], "seconds": 41.0, "changed_in_working_copy": ["E1"]}
```

- Unlike the MCP tool, `problems` holds the problems the second look rejected, with `second_look: "rejected"`, so the page can offer every problem on a button (none is shown until the reader asks). `second_look` is `confirmed`, `rejected` or `not checked again`.
- `changed_in_working_copy` lists the labels of the cited excerpts whose added and kept lines differ from the same line numbers of the file as it is now (read through the workspace). A deleted or unreadable file counts as changed; an excerpt of only removed lines is never listed.
- Every text is masked as in `rip review --ask-model`. An excerpt's `path` is the real path, so the page can open it; where masking would change a path, `path` is `null` and the excerpt cannot be opened.
- When nothing is staged that the model can read (only secret files, lock files and the like), no model is chosen or asked: `opinion` follows `impact` with empty `model` and `runs_on`, no `changes` or `problems`, and the files in `left_out`.
- The opinion is untrusted text written by a model that read the staged code. It can be wrong, and the staged code is sent to wherever that model runs (`runs_on`).
- Closing the connection stops the review before its next request to the model. A request to the model that is already running is not interrupted: it finishes, and its answer is dropped.

**Errors before the stream starts:** `403` for a folder that is not a registered project, `404` for a folder that does not exist, `400` for a folder that is not in a git repository or is not the top of its repository (the message names the top folder), `401` without the token.

---

## Editing

| Method | Path | Operation ID | Description |
|--------|------|-------------|-------------|
| POST | `/editing/edit` | `planEdit` | Generate a ChangeSet (no mutation) |
| POST | `/editing/apply` | `applyChangeSet` | Apply a ChangeSet with snapshot |
| POST | `/editing/rollback` | `rollbackChangeSet` | Rollback to a snapshot (204 No Content) |

### POST /editing/edit

**Request:** `EditRequest`

**Response:** `EditResponse` — proposed changes

### POST /editing/apply

**Request:** `ApplyRequest` — `repository_root`, `change_set`

**Response:** `ApplyResponse` — `snapshot_id: str`

### POST /editing/rollback

**Request:** `RollbackRequest` — `repository_root`, `snapshot_id`

**Response:** `204 No Content`

### Proposals (preferred)

| Method | Path | Operation ID | Description |
|--------|------|-------------|-------------|
| POST | `/editing/proposals` | `proposeEdits` | Store search/replace operations as a proposal with a diff |
| POST | `/editing/proposals/plan` | `planEditProposal` | Let the edit model write the edits from an instruction |
| GET | `/editing/proposals` | `listEditProposals` | Proposals, newest first |
| GET | `/editing/proposals/{id}` | `getEditProposal` | Diff, status, validation results |
| POST | `/editing/proposals/{id}/apply` | `applyEditProposal` | Apply by id (snapshot, all-or-nothing), then validate |
| POST | `/editing/proposals/{id}/reject` | `rejectEditProposal` | Reject a pending proposal |
| POST | `/editing/proposals/{id}/rollback` | `rollbackEditProposal` | Undo an applied proposal |
| GET / PUT | `/editing/validation` | `getValidationConfig` / `updateValidationConfig` | The project's validation commands |
| POST | `/editing/validation/run` | `runValidation` | Run validation commands now |

Proposal errors: `400` for operations that do not apply (the message lists each one), `404` unknown proposal, `409` wrong state (for example applying twice) or a file changed since the proposal was made.

**Errors:** `403` for a root that is not a registered RIP project; `409` when a file no longer matches the edit's `original_content` (apply) or changed after the apply (rollback); `500` when a failed apply could not be fully reverted (the message names the snapshot to roll back with).

**See:** [Editing Architecture](../architecture/backend/editing.md)

---

## Workspace

Read-only repository tools for external clients. Every endpoint takes `root_directory` (a registered project root) and repository-relative paths.

| Method | Path | Operation ID | Description |
|--------|------|-------------|-------------|
| GET | `/workspace/file` | `readWorkspaceFile` | Line range of a text file (max 2,000 lines per call) |
| GET | `/workspace/tree` | `listWorkspaceTree` | Paginated directory tree, ignored and protected directories skipped |
| GET | `/workspace/search/text` | `searchWorkspaceText` | Literal or regex line search, optional `path_glob` |
| GET | `/workspace/symbols` | `findWorkspaceSymbols` | Class, function and method definitions (Python only) |
| GET | `/workspace/graph` | `getWorkspaceFileGraph` | What uses a file (`path`), or one definition of it (`name`), and what it uses |
| GET | `/workspace/search/semantic` | `searchWorkspaceSemantic` | Indexed chunks ranked by similarity |

**Errors:** `400` invalid argument, path outside the root, protected path, or secret-like file; `403` unregistered root; `404` missing file or directory, or a `name` the file does not define; `413` file over 1 MB; `415` binary or non-UTF-8 file; `409` (semantic search) index built with a different embedding model.

**See:** [Workspace Architecture](../architecture/backend/workspace.md)

---

## Models

| Method | Path | Operation ID | Description |
|--------|------|-------------|-------------|
| GET | `/models` | `listModels` | Models installed in the local Ollama server |
| GET | `/settings/model` | `getActiveModel` | The model chat uses (resolved) |
| PUT | `/settings/model` | `updateActiveModel` | Set the primary model to an installed Ollama model |
| GET | `/models/configuration` | `getModelConfiguration` | Full configuration, file path, and which API keys are set (never their values) |
| PUT | `/models/configuration` | `updateModelConfiguration` | Validate and save a configuration; applies on the next request |
| GET | `/models/effective` | `getEffectiveModels` | Effective model per operation and the level it came from |

A missing API key or unusable configuration returns **400** with a message naming what to fix. An invalid configuration body returns **422** and is not saved.

**See:** [Model Configuration](../architecture/backend/models.md)

---

## System

| Method | Path | Operation ID | Description |
|--------|------|-------------|-------------|
| GET | `/system/status` | `getSystemStatus` | Backend and provider health |
| GET | `/system/capabilities` | `getSystemCapabilities` | Feature discovery for frontend |
| GET | `/system/version` | `getSystemVersion` | Application + API version info |
| GET | `/system/eval-runs` | `listEvalRuns` | Latest saved eval run of each kind |
| GET | `/system/mcp-connection` | `getMcpConnection` | Commands that connect an MCP client to a repository |

### GET /system/eval-runs

**Response:** `EvalRunsResponse` — `runs` (the newest run of each kind, in the order `retrieval`, `answers`, `review`; kinds with no run are left out) and `directory` (the folder the eval commands save to, `.eval-runs/` at the repository root). Each run: `kind`, `finished_at`, `set` and `model` (or `null`), `summary` (metric name to number), `file` (its file name). Unreadable or malformed files are skipped. Files named as the eval commands name them (`<kind>-<UTC time>.json`) are read newest name first, stopping at the first valid run, and one whose content is another kind is skipped; files saved under other names are compared by `finished_at`. Settings shows these under Accuracy.

### GET /system/mcp-connection

**Query:** `root_directory: str` — must be an absolute path (`400` otherwise).

**Response:** `McpConnection` — `python` (the backend's Python executable), `backend_directory`, `root_directory`, `claude_command` (a ready `claude mcp add ...` command) and `mcp_json` (the `.mcp.json` text), with paths quoted for the backend's operating system. Settings shows both under MCP with copy buttons. It does not report whether a server is running.

---

## Common Response Patterns

All endpoints return standardized error responses:

- **400 Bad Request** — the request is well-formed but cannot be processed
- **401 Unauthorized** — missing or wrong API token (every endpoint except `/health`)
- **403 Forbidden** — the root is not a registered RIP project
- **404 Not Found** — resource not found
- **409 Conflict** — stale edit, unsafe rollback, or incompatible index
- **413 / 415** — file too large / not text (Workspace)
- **422 Unprocessable Entity** — request validation failed (FastAPI's default format)
- **500 Server Error** — unexpected failure

Requests whose `Host` header is not in `RIP_SERVER_ALLOWED_HOSTS` (default `localhost,127.0.0.1`) are rejected with **400** before reaching any endpoint. This blocks DNS rebinding.

Domain errors return `{"detail": "<message>"}`.

---

## Related Documents

| Document | Link |
|----------|------|
| Architecture Overview | [architecture/system-overview.md](../architecture/system-overview.md) |
| Project Management | [architecture/backend/project-management.md](../architecture/backend/project-management.md) |
| Repository | [architecture/backend/repository.md](../architecture/backend/repository.md) |
| Chat | [architecture/backend/chat.md](../architecture/backend/chat.md) |
| Editing | [architecture/backend/editing.md](../architecture/backend/editing.md) |
| Workspace | [architecture/backend/workspace.md](../architecture/backend/workspace.md) |
| Model Configuration | [architecture/backend/models.md](../architecture/backend/models.md) |
