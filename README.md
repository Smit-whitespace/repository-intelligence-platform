<div align="center">

# Repository Intelligence Platform (RIP)

**Local-first repository intelligence for people and AI agents.**

<a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-blue.svg" alt="License: MIT"></a>
<img src="https://img.shields.io/badge/python-3.12+-blue.svg" alt="Python 3.12+">
<img src="https://img.shields.io/badge/node-20+-green.svg" alt="Node 20+">

</div>

RIP indexes your codebase on your own machine. By default everything runs locally with Ollama — no cloud services, no API keys. Hosted models (OpenAI-compatible APIs, Anthropic) are an explicit opt-in, per operation.

It helps developers **understand, query, and safely modify codebases** by building repository-aware context that can be retrieved and supplied to an LLM — and AI agents such as Claude Code can use the same repository tools over MCP instead of building their own indexing.

Instead of treating a repository as a collection of isolated text chunks, RIP provides a structured pipeline for turning a codebase into something both **developers and AI tools can query intelligently**.

---

## ✨ Features

- **💬 Repository-Aware Chat** — Ask questions about your codebase in natural language. RIP retrieves relevant repository context and answers based on the code that actually exists.

- **🔎 Semantic Retrieval** — Uses vector embeddings to identify relevant code for a query. Results are ranked, deduplicated, and assembled into focused context before generation.

- **✏️ Reviewable Editing** — Describe a change (or let an agent propose one), review the diff, then apply it. Edits are exact search/replace operations applied by proposal id, with a snapshot, all-or-nothing writes, conflict detection, rollback, and your own validation commands (for example `pytest -q`) run afterwards.

- **🛡️ Checks Before Commit** — `rip review --staged` checks staged changes for what AI coding tools tend to get wrong: secrets copied into tests or example files, keys of a known shape in any text file, weakened tests, silenced errors, and removed names that other files still import. No model, no network; an optional pre-commit hook runs it on every commit.

- **🧭 What Uses What** — RIP reads Python, TypeScript and JavaScript into a graph of the code. `rip review --staged --impact` lists the places a change may have broken, the Graph tab beside a file shows what uses it and what it uses, and agents get the same over MCP. `rip-rules.toml` says which files may not import which, and `rip boundaries` checks it. The lists can miss a use, and say so: in this repository 97.7% of the uses of public Python methods outside tests are found, in httpx it was 86.2%. See [Code Graph](docs/architecture/backend/graph.md) and [ADR-0026](docs/adr/adr-0026-code-graph.md).

- **🔍 A Second Reader (opinion)** — `rip review --staged --ask-model` asks your configured model, which sees only the staged change, to describe what changed and to name possible problems. Every line cites the code it rests on or is marked unverified, and it can be wrong: with `qwen3:8b`, 17 of 24 held-out buggy changes were described in a way that names the bug, but only 38% of sampled lines were correct, and 11 of 24 fine changes drew a possible problem. So possible problems are hidden by default (`--all` shows them). Staged code stays on your machine unless you choose a hosted review model. The same review is a Review page in the app and the MCP tool `review_staged_changes`. See [Review](docs/architecture/backend/review.md#the-models-opinion) and [ADR-0025](docs/adr/adr-0025-model-review.md).

- **🔗 Cited Answers** — Each sentence in an answer that names code ends in a link to the few lines it came from, and a click opens them highlighted in the code panel. RIP checks that the model was shown those lines and that the file still has them; a sentence without a valid link is marked unverified, and the chat says how many claims are cited. "Cited" means the lines exist, not that the sentence is true: with `qwen3:8b`, about 3 claims in 4 are cited, and the share the code does not support is measured on a sample (see [Chat](docs/architecture/backend/chat.md#measuring-answer-quality)). The MCP tool `answer_question` returns the same checked citations to agents.

- **🤖 MCP Server for AI Agents** — `python -m app.mcp_server --root <repo>` gives Claude Code, Claude Desktop and other MCP clients read, search, symbol, semantic-search, question-answering with checked citations, what-uses-what, review, reindex and (opt-in) editing tools for one repository. Settings shows the exact command to connect one.

- **🧩 Configurable Models** — A required primary model, optional per-capability and per-task overrides, and a separate embedding model; Ollama, any OpenAI-compatible API, or Anthropic. The Settings page shows which model each operation uses and why.

- **♻️ Always-Current Search** — Respects `.gitignore`. Chat and semantic search first update the files changed since indexing, so answers reflect the code as it is now.

- **🖥️ Code Beside the Screen** — Click a file in a proposed edit (it opens at the change) or on the Dashboard, and a read-only code panel shows it beside the screen you're on; "Open in editor" jumps to it in VS Code. An icon rail and a project switcher over your recent projects keep every screen one click away.

- **🎨 Themes** — Workbench dark and light, Paper, and Instrument, or follow the system. Text meets WCAG AA contrast in every theme, checked by a test for each colour pair the screens use.

- **📊 Dashboard and Accuracy** — Index state, languages, and the largest and recently changed files of the open project or any recent one. Settings shows the latest measured search, answer and review accuracy, from runs saved in `.eval-runs/`.

- **📁 Project Management** — Open a local project and let RIP manage repository scanning, indexing state, and project-local persistence.

- **🔒 Local-First Execution** — Repository analysis, retrieval, model inference, and editing workflows stay on your machine unless you assign an operation to a hosted model.

---

## 🧠 Why Repository Intelligence?

LLMs can reason well about code **when they receive the right context**.

The difficult part is often deciding:

- Which files matter for this question?
- Where is a behavior implemented?
- Which pieces of code are related?
- What context should be sent to the model?
- What should be inspected before modifying the repository?

RIP focuses on that layer between the **repository** and the **model**.

```text
Repository
    ↓
Scanning / Chunking
    ↓
Indexing
    ↓
Retrieval
    ↓
Repository-Aware Chat
    ↓
Controlled Editing
```

The goal is to make repository understanding a reusable capability — for developers in the RIP app, and for AI agents through the MCP server.

---

## 🏗️ Architecture

RIP is built as a modular pipeline with clear subsystem boundaries:

| Subsystem | Responsibility |
|-----------|---------------|
| **Repository** | Scan, chunk, and manage repository files |
| **Indexing** | Embed chunks and store them in a vector database |
| **Retrieval** | Search indexed content by semantic similarity |
| **Chat** | Orchestrate retrieval, prompt assembly, and LLM generation |
| **Workspace** | Read-only, path-safe repository tools shared by REST and MCP |
| **Editing** | Proposals, review, apply, validation, and rollback of code changes |
| **Review** | Checks on staged changes, import rules, and a model's opinion on request |
| **Graph** | What uses what, in Python, TypeScript and JavaScript |
| **Models** | Provider adapters and task → capability → primary model resolution |
| **MCP Server** | Exposes the workspace, indexing, and editing tools to AI agents |

Every subsystem exposes a defined interface with concrete implementations behind it.

Components are wired through dependency injection, keeping the system testable and allowing individual parts of the repository-intelligence pipeline to evolve independently.

---

## 🔐 Privacy & Offline-First

RIP is designed around local execution.

- **Local by default** — With the default configuration, repository scanning, retrieval, inference, and editing run locally with Ollama. A hosted provider is used only for the operations you assign to it ([ADR-0018](docs/adr/adr-0018-hosted-model-providers.md)); API keys are read from environment variables and never stored or returned.
- **No telemetry** — No analytics, crash reporting, or usage tracking is built into RIP, and ChromaDB's telemetry is disabled.
- **Safe by construction** — Tools only operate on registered project roots, never read secret-like files (`.env`, keys), never write `.git` or RIP's own storage, and the API only accepts requests addressed to `localhost` that carry your per-user API token ([ADR-0020](docs/adr/adr-0020-local-api-token.md)). RIP signs the proposals, snapshots, and validation commands it stores, so a cloned repository cannot smuggle in its own ([ADR-0019](docs/adr/adr-0019-signed-project-state.md)).
- **Project-local storage** — Indexes, snapshots, and project metadata live inside:

```text
<project-root>/.rip/
```

Persistence identity comes from the **opened project root**, not the process working directory.

---

## 🚀 Quick Start

### Prerequisites

- Python 3.12+
- Node.js 20+
- [Ollama](https://ollama.com/)
- `nomic-embed-text`
- `qwen3:8b`

Pull the required models:

```bash
ollama pull nomic-embed-text
ollama pull qwen3:8b
```

### Setup

```bash
# Clone
git clone https://github.com/Smit-whitespace/repository-intelligence-platform
cd repository-intelligence-platform

# Install backend dependencies
uv sync

# Install frontend dependencies
cd frontend
npm install
cd ..
```

### Run

Start the backend:

```bash
cd backend
uv run python -m uvicorn app.main:app --reload
```

On Windows, if `uv` fails with:

```text
uv trampoline failed to canonicalize script path
```

run:

```bash
.venv\Scripts\python.exe -m uvicorn app.main:app --reload
```

Start the frontend in another terminal:

```bash
cd frontend
npm run dev
```

Open the **sign-in link** the backend prints when it starts (the `open_this_link=http://localhost:5173/?code=…` line). It signs the app in with your API token, which RIP creates in `~/.rip/api.token`; you only need to do this once per browser. The link works for one browser tab, for ten minutes, and never contains the token itself; if signing in times out, the app offers to try again. Restart the backend for a new one, or paste the token from that file.

> The backend resolves project persistence from the **opened project root** (`<project-root>/.rip/`), never from the process working directory. The backend can therefore be started from a different directory without changing the persistence identity of the opened project.

### Connect an AI agent (optional)

Register RIP as an MCP server in Claude Code, Claude Desktop, or another MCP client; see the [MCP Server guide](docs/architecture/backend/mcp-server.md) for the exact commands.

---

### Install and review before commit

`rip review --staged` checks your staged git changes for what AI coding tools tend to get wrong: a secret copied into a test or an example file, a key in any other text file, a test skipped or stripped of its assertions, an error silenced or swallowed, a removed name that is still imported. It needs no model and no network, and takes well under a second on a typical commit. It is a floor, not a guarantee: it catches common, literal forms, and "0 findings" does not mean "safe".

Install RIP as an isolated tool, so the `rip` command works in any git repository:

```bash
uv tool install --from . repository-intelligence-platform   # or: pipx install .
```

Then, in any repository:

```bash
rip review --staged                  # check what you have staged
rip review --install-hook            # run it on every commit; warns
rip review --install-hook --block    # run it on every commit; blocks
rip review --staged --impact         # also list the places the change may have broken (never in the hook)
rip boundaries                       # check every tracked file against the import rules in rip-rules.toml
rip review --staged --ask-model      # also ask the configured model (never in the hook)
rip review --staged --ask-model --all   # ... and show every possible problem it raised
```

What blocks: a staged secret file (`.env`, keys) always blocks the commit, in every mode, and RIP never reads its content. With `--block`, every other open finding also blocks, except informational ones. Without it, they are only reported. If you commit from a GUI git client, use `--block`: those clients hide the output of a hook that succeeds. Accepting a finding on purpose, the checks and their measured noise are in [Review](docs/architecture/backend/review.md), [ADR-0023](docs/adr/adr-0023-ai-code-checks.md) and [ADR-0026](docs/adr/adr-0026-code-graph.md).

`--ask-model` adds a model's opinion after the findings, and it never blocks: it describes the staged change, cites each line, and hides its possible problems unless you pass `--all`. It uses a model set for review, or your primary model only if that runs on this machine; it never sends staged code to a hosted model you did not choose for review. It can be wrong, and the numbers are in [Review](docs/architecture/backend/review.md#results-of-the-measurement).

The internal packages kept their names, so the MCP launch command is unchanged and `.mcp.json` users need no change.

---

## 📚 Documentation

The repository contains detailed architecture, development, reference, and project-direction documentation.

- [**START-HERE**](docs/START-HERE.md) — Begin here if you're new to the project
- [**Architecture Overview**](docs/architecture/system-overview.md) — System structure and architectural decisions
- [**Vision & Roadmap**](docs/vision/README.md) — Project direction and future plans
- [**Development Guide**](docs/development/environment.md) — Development environment setup
- [**API Reference**](docs/api/README.md) — API documentation
- [**Model Configuration**](docs/architecture/backend/models.md) — Local and hosted models, per-capability overrides, embeddings
- [**MCP Server**](docs/architecture/backend/mcp-server.md) — Connect Claude Code, Claude Desktop, or other MCP agents to RIP
- [**Reference**](docs/reference/glossary.md) — Glossary, configuration, and supporting references

---

## 📸 Screenshots

![A cited answer opens its lines in the code panel, the Graph tab shows what uses the file, a proposed edit is applied with tests passing, and the Review page lists the places a staged change may have broken](docs/images/demo.gif)

*Ask about the code and open the lines an answer cites, see what uses a file, apply a reviewed edit with its tests, then check a staged change for the places it breaks. Played a little faster than real time, with the waits for the local model cut short. ([MP4](docs/images/demo.mp4))*

| Review before commit | What uses what |
|---|---|
| ![The Review page listing three places that a staged change did not update, with one of them open in the code panel](docs/images/review.png) | ![The Graph tab of the code panel, listing the lines that use a file](docs/images/graph.png) |
| **Cited answers** | **Reviewable editing** |
| ![A chat answer whose sentences link to lines of code, one of them marked unverified, with the cited lines highlighted in the code panel](docs/images/chat.png) | ![An applied edit with validation passed, its diff, and the changed file in the code panel](docs/images/editing.png) |
| **Dashboard** | **Settings (Workbench light)** |
| ![Index state and repository statistics, with a file open in the code panel](docs/images/dashboard.png) | ![The effective model per operation and the theme choice, in the Workbench light theme](docs/images/settings.png) |

---

## 🚧 Project Status

RIP is under active development.

Repository scanning, indexing, retrieval, chat, reviewable editing, checks before commit, the code graph, a model's opinion on staged changes, model configuration, the MCP server, cited answers and the app's themes and code panel are functional and covered by tests:

```text
repository → indexing → retrieval → chat → editing
                                  ↘ MCP server for agents
staged changes → rip review → pre-commit hook
                ↘ --impact → places the change may have broken (never blocks)
                ↘ --ask-model → model opinion (cited, never blocks)
```

Development pauses after Sprint 20, the code graph. [While Development Is Paused](docs/development/while-paused.md) says what to watch for, and the [roadmap](docs/roadmap/README.md) what comes after: report mode first.

See the [vision document](docs/vision/README.md) for the broader project direction.

---

## 🤝 Contributing

Contributions are welcome.

Please read [CONTRIBUTING.md](CONTRIBUTING.md) and the [Code of Conduct](CODE_OF_CONDUCT.md) before getting started.

---

## 📄 License

Licensed under the [MIT License](LICENSE).

Copyright © 2026 Smit-whitespace.
