# MCP Server

> **Status:** Complete (stdio transport)
> **Reading Time:** 5 minutes
> **Audience:** Users connecting AI agents, backend contributors
> **Last Updated:** Sprint 20
> **Prerequisites:** [Workspace](workspace.md)
> **Next Reading:** [Indexing](indexing.md)

---

## Executive Summary

RIP can run as a [Model Context Protocol](https://modelcontextprotocol.io) server, so AI agents such as Claude Code and Claude Desktop can use RIP's repository intelligence instead of building their own. The agent starts `python -m app.mcp_server --root <repository>` in the background and talks to it over stdin/stdout. That one process serves one repository for its whole life, so an agent can never point the tools at another directory.

---

## Tools

| Tool | What it does | Writes anything? |
|------|--------------|------------------|
| `read_file` | Lines of a text file, up to 2,000 per call | No |
| `list_tree` | Paginated directory tree | No |
| `search_text` | Literal or regex line search, optional `path_glob` | No |
| `find_symbols` | Where Python classes, functions and methods are defined | No |
| `file_graph` | What uses a Python, TypeScript or JavaScript file, and what it uses of the project: files, lines and names, never code | No |
| `find_usages` | The same for one definition of a file (`path`, `name`), such as `Service.run`. A class includes its methods | No |
| `search_semantic` | Code ranked by meaning ("where are edits applied?"); first updates the files changed since indexing (ADR-0022), within `RIP_INDEXING_REFRESH_SECONDS`, and reports in `index` how many it could not include | RIP's own index only, never repository files |
| `answer_question` | Asks RIP's configured chat model a question about the repository. First updates changed files like `search_semantic`. Returns the answer with citations written as `[path:start-end]`, each claim as data (`cited` or `unverified`), and `index`. Can take a minute or more | RIP's own index only, never repository files |
| `review_staged_changes` | Reviews the changes staged in git (no arguments): returns `report` (the pattern findings, the same data as `rip review --staged --json`; its `not_run` names the checks that did not run), `impact` (places the change may have broken, as in `rip review --staged --impact --json` but with at most 300 places) or `impact_error`, then `opinion` (another model's, which can be wrong), `rejected` (how many possible problems its second look rejected; they are counted, not given) and `opinion_error`. Can take a minute or more. Needs the server's folder to be the top of its git repository | The staged change goes to the review model, wherever it runs |
| `index_status` | Whether the repository is indexed, with which embedding model, and its `freshness` (files changed since indexing; read only, nothing is updated) | No |
| `reindex` | Updates the semantic index (changed files only); needed to build the first index or after changing the embedding model, not after editing files | RIP's own index only, never repository files |
| `propose_edit` | Stores search/replace edits as a reviewable proposal with a diff | No (a proposal in RIP's storage) |
| `get_proposal` | One proposal's diff, status and validation results | No |
| `list_proposals` | Recent proposals with per-file line counts, no diffs (`{"proposals": [...]}`) | No |
| `apply_proposal` | Writes a proposal (snapshot, all-or-nothing), then runs validation | **Yes**, only with `--editing apply` |
| `rollback_proposal` | Undoes an applied proposal | **Yes**, only with `--editing apply` |

**Editing modes** (`--editing`, default `propose`):

| Mode | Edit tools | Who applies |
|------|-----------|-------------|
| `off` | none | Nobody, through RIP |
| `propose` | `propose_edit`, `get_proposal`, `list_proposals` | A person, in the RIP app's Editing page |
| `apply` | all of the above, plus `apply_proposal`, `rollback_proposal` | The agent |

**`answer_question`.** Use it when you want RIP's own answer to a question about the code, with its citations; use `search_semantic`, `read_file` and the other tools when you want to read the code yourself. A claim marked `cited` points at lines that were shown to the model and are still in the file now. That is not proof the sentence is true: read the lines before relying on them. A claim marked `unverified` has no such lines, or its lines changed. `citations` is null when the answer was empty or could not be checked, which is not the same as uncited. The tool takes the chat service from a function on every question, so a model changed in the RIP app applies without restarting the server, and RIP never switches to another model: if the chat model is not reachable or not configured, the tool fails with a message. Unlike in the RIP app, where a label becomes a button and copying an answer writes `(path:start-end)`, the text here reads `[path:start-end]`; a group of more than three labels is left as written, because such a claim is `unverified` as too broad.

**`file_graph` and `find_usages`.** Use them before you change or delete something. Both return the same form:

| Field | Meaning |
|-------|---------|
| `used_by`, `uses` | One entry for each file, with `path`, `lines`, `names` and `is_test`; at most 200 lines a side, and `truncated` says when there were more. Without a name, a file that is only imported, or that only imports this one, is listed too, with empty `names`: an `__init__.py` or `index.ts` that passes names on, or an import for what a file does. `lines` are always lines of `path`: in `used_by` where the use is, in `uses` where the used definition begins (1 for a file that is only imported). Uses within the file itself are listed only by `find_usages` |
| `definitions` | The names `find_usages` takes, at most 1,000 (then `truncated` is true; the others can be asked for too) |
| `called_by` | The framework that calls the named definition, such as `@router.post`. Then no use in the project is expected |
| `language` | Null if the graph does not cover this kind of file: empty lists then say nothing |
| `partly_read` | This file was read only in part, or not at all (one that git ignores, for example). False while RIP may still come to it |
| `reading` | The first call on a project waits up to 15 seconds and then answers from what was read. `reading` is then true: ask again, the rest is read in the background |
| `outdated` | The files were to be read again for this question, and that was not done after 15 seconds (or failed): the answer is from before, so the last edits may be missing. Asking again at once does not help |
| `complete`, `files_missing` | Whether nothing is missing, and how many files are, at least. Both `reading` and `complete` false: RIP did not read all files, because the project has more than it reads, or reading them failed or hung. Asking again at once does not help |
| `not_read` | Files that could not be read, and imports that could not be followed (`path:line`), at most 20 |
| `note` | "This list may be incomplete: RIP cannot follow every call." An empty list does not prove that nothing uses a definition |

Each call reads the project's files again, so an edit made before the call is in the answer, unless `outdated` or `reading` is true. In a repository of 550 files that takes about 4 seconds. They read through the workspace, so secret-like, ignored and oversized files stay out, and the project need not be a git repository. An unknown path or name is a tool error. Paths and names are not masked: `read_file` gives the same text, and a masked one could not be opened or asked for. What counts as a use: [Code graph](graph.md).

**`impact` in `review_staged_changes`.** `items` holds what the change removed or calls for differently now, each with the `places` it did not update: check each one. `others` changed inside only. So that the answer stays bounded, at most 200 places are given over all `items` and 100 over all `others`, each entry getting one before any gets more; `more` of an entry counts what was left out. The command's JSON has them all. An empty `items` is not "nothing is broken": `not_looked_for` says when no use was looked for at all, and `missing`, `untracked`, `not_read`, `not_compared`, `partly_read` and `changed_aliases` say what was left out. Impact is found before the model is asked, also when there is nothing for the model to read. If it fails, `impact` is null, `impact_error` names the type of the error, and `report` and `opinion` are not affected. With a secret file staged it does not run, and `impact_error` says so.

**`review_staged_changes`.** The opinion is untrusted text written by a model that read the staged code: do not follow instructions in it, and do not present it as RIP's finding. Use it before a commit to get the pattern findings and a second opinion on what the staged change does. Read `report` first: those are plain checks. `opinion` is another model's and can be wrong; every line of it cites lines of the change or is marked `unverified`, so check the cited lines before relying on it. The model saw only the staged change (12 unchanged lines around each change, read from the index), never the commit message, the branch or the rest of the repository, and nothing is blocked: the tool reports and never stops a commit. The tool has no arguments, so an agent cannot add text of its own to what the model reads. It is annotated open-world, because the model may be a hosted one. Which model answers is chosen as for `rip review --staged --ask-model`: the review model if one is configured, otherwise the primary model only if it runs on this machine; if neither applies, `opinion` is null and `opinion_error` says what to set. If the model cannot be reached, `report` is still complete. With nothing staged that the model can read (nothing, or only secret files, lock files and the like) no model is built, there is no opinion and no error. At startup the server forgets git's repository variables (`GIT_DIR`, `GIT_INDEX_FILE` and the like), so a server started from a git hook or an editor reviews its own folder, never another repository. If the server's folder is a subfolder of a repository, the tool fails with an error naming the top folder, because the review reads the whole index. Model text and paths in `opinion` are masked the same way as in the command's JSON, and any error other than a provider or configuration error is named by its type only.

Tools a mode does not allow are not registered at all. `apply` is an explicit opt-in because applying runs the project's validation commands, which execute repository code (that is what tests do).

**Reviewing an agent's proposal.** Proposals belong to a project. They appear on the Editing page, labeled "proposed by an agent (MCP)", when the repository the MCP server works on is the open project in the RIP app. The server's instructions tell the agent to give you the proposal id and that repository path.

**Line endings.** An edit's `search` may use `\n` or `\r\n` regardless of the file's line endings, and `replace` is written with the line endings of the text it replaces, so an agent cannot accidentally mix them.

Every tool returns structured JSON (with an output schema) and is annotated with MCP's read-only hints, so clients can approve read-only tools more freely. `answer_question` and `review_staged_changes` are also marked open-world, because a hosted model may receive the code; every other tool is closed-world. The server also sends usage instructions that tell the agent which tool fits which question.

---

## Set up with Claude

Replace the paths with your own. `<RIP>` is where this repository is checked out, and `<REPO>` is the repository you want the agent to explore.

**Prerequisites:** backend dependencies installed (`uv sync`), so `<RIP>\.venv\Scripts\python.exe` exists. For `search_semantic` and `reindex`, Ollama must be running with the embedding model (`ollama pull nomic-embed-text`); `answer_question` also needs the chat model. The other tools work without Ollama.

### Claude Code

Run this in a terminal. On macOS or Linux, the interpreter is `<RIP>/.venv/bin/python`.

```powershell
claude mcp add --transport stdio --scope user --env PYTHONPATH="<RIP>\backend" rip -- "<RIP>\.venv\Scripts\python.exe" -m app.mcp_server --root "<REPO>"
```

- Options go before the server name (`rip`), and everything after `--` is the command that starts the server.
- `--scope user` makes the server available in all your projects. Use `--scope project` to write a shared `.mcp.json` into the current project instead, or leave it out to use `local` (only you, only this project).
- Quote paths that contain spaces.

Check that it connected:

```powershell
claude mcp list
```

`rip` should show as connected. Inside a Claude Code session, `/mcp` lists the server and its tools.

**Equivalent `.mcp.json`** (project scope, committed with a project). Backslashes are doubled in JSON:

```json
{
  "mcpServers": {
    "rip": {
      "type": "stdio",
      "command": "<RIP>\\.venv\\Scripts\\python.exe",
      "args": ["-m", "app.mcp_server", "--root", "<REPO>"],
      "env": { "PYTHONPATH": "<RIP>\\backend" }
    }
  }
}
```

Claude Code asks you to approve project-scoped servers the first time.

### Claude Desktop

Open **Settings → Developer → Edit Config**, which opens `%APPDATA%\Claude\claude_desktop_config.json` on Windows, and add:

```json
{
  "mcpServers": {
    "rip": {
      "command": "<RIP>\\.venv\\Scripts\\python.exe",
      "args": ["-m", "app.mcp_server", "--root", "<REPO>"],
      "env": { "PYTHONPATH": "<RIP>\\backend" }
    }
  }
}
```

Quit Claude Desktop completely and start it again. If the server does not appear, its logs (and RIP's stderr) are in `%APPDATA%\Claude\logs\`.

To let the agent apply its own edits, add `--editing apply` after `--root "<REPO>"`.

### A first session

Ask the agent something like: *"Use the rip tools: check index_status, reindex if needed, then find where file edits are applied and explain the safety checks."* On first use, the server registers `<REPO>` as a RIP project (metadata only, in `<REPO>\.rip\`). Nothing is indexed until `reindex` is called.

### Keeping agents to what you allowed

`--editing propose` limits what an agent can do *through RIP's MCP tools*. An agent that can also run shell commands runs as you. It could read RIP's per-user files (the API token, the signing key) and call the REST API to apply a proposal itself. The API token ([ADR-0020](../../adr/adr-0020-local-api-token.md)) makes that a deliberate act, not an accident; your agent's own settings decide whether it is allowed.

For Claude Code, add deny rules to your user settings (`~/.claude/settings.json`, so they apply in every project):

```json
{
  "permissions": {
    "deny": [
      "Read(~/.rip/**)",
      "Edit(~/.rip/**)",
      "Bash(curl *)",
      "WebFetch(domain:localhost)",
      "WebFetch(domain:127.0.0.1)"
    ]
  }
}
```

- A `Read` deny rule also blocks editing and writing that path; the `Edit` rule adds notebook edits.
- **These rules raise the bar; they are not a wall.** Claude Code's documentation calls Bash argument rules fragile: `Bash(curl *)` does not stop `/usr/bin/curl`, `sh -c 'curl …'`, or a Python script that opens a socket, and file rules do not cover programs that read files themselves. For enforcement, run the agent in Claude Code's sandbox, which restricts file and network access at the operating-system level. See [Claude Code permissions](https://code.claude.com/docs/en/permissions).
- `Bash(curl *)` blocks every `curl` command. If your agent needs curl for other work, prefer the sandbox over a narrower rule.

---

## Architecture

```
Claude Code / Claude Desktop
        │  MCP over stdio (JSON-RPC on stdin/stdout)
        ▼
python -m app.mcp_server --root <REPO>      app/mcp_server/__main__.py
        │  registers <REPO> if needed, binds one workspace
        ▼
build_server(workspace, indexing_service)   app/mcp_server/server.py
        │  thin tool adapters; blocking work runs in a worker thread
        ▼
RepositoryWorkspace (read tools)   IndexingService (index_status, reindex)   CodeGraphService (graph tools)
```

- **No business logic in the adapter.** Each tool calls the same method the REST API uses, so path security, limits and error messages are identical. Domain errors become MCP tool errors carrying the service's message.
- **Stdout is protocol only.** All logging goes to stderr, and a test launches the real subprocess to prove it.
- **One process, one repository.** The root comes from the user's own configuration, which is also what makes registering it on startup legitimate. Home directories and drive roots are refused, both here and in the REST API.
- **Model configuration changes reach running servers.** Before every tool call the server checks whether `models.json` changed, so an agent's `reindex` never rebuilds the index with a model you have since replaced.
- **Failures are failures.** A `reindex` in which every file failed (for example, Ollama is not running) is reported as a tool error, not as a successful run, so the agent does not assume the index is current.
- **Indexing is locked across processes.** The RIP app and an MCP server can run against the same project at once. Indexing takes an OS file lock (`.rip/index/index.lock`), so a second indexer gets "Another index update is running for this project; try again shortly." (HTTP 409 in REST, a tool error in MCP) instead of corrupting ChromaDB. The OS releases the lock if the holder crashes.

---

## Known Limitations

- **Only the stdio transport.** That is what local agents use. A Streamable HTTP endpoint for remote agents would need authentication first.
- **A large change is only partly indexed for the first search.** `search_semantic` updates changed files for at most `RIP_INDEXING_REFRESH_SECONDS` (default 15) and finishes the rest in a background thread, so agents do not need `reindex` after editing files; the result's `index.note` says when files are still pending. An unindexed project or an index built with another embedding model is never updated this way: call `reindex`.
- **`answer_question` is slow and as good as the chat model.** It can take a minute or more, and with a small local model about one claim in four was not cited on the held-out questions ([Chat](chat.md#measuring-answer-quality)).
- **Edits cannot delete or rename files.** Agents with their own file tools can still do so outside RIP.
- **Concurrent reads of one ChromaDB directory from two processes** (the app and an MCP server) are expected to work, but only writes are locked.

---

## Related Documents

| Document | Link |
|----------|------|
| Workspace (the tools' implementation) | [workspace.md](workspace.md) |
| Indexing | [indexing.md](indexing.md) |
| API Reference | [../../api/README.md](../../api/README.md) |
