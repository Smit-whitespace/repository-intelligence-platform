# Dependency Map

> **Status:** Complete
> **Last Updated:** Sprint 20

What each part of `backend/app/` imports from the others, read from the import statements on 2026-12-22 (Graph on 2026-12-23). If this page and the code disagree, the code is right and this page needs fixing.

---

## Subsystem Dependencies

An arrow means "imports". To keep the picture readable it leaves out Core, which almost every part imports, and the three outer parts (API, MCP server, `rip` command), which nothing in this picture imports.

```mermaid
graph TD
    PM["Project Management"] --> REPO["Repository"]
    PM --> IDX["Indexing (index and retrieval)"]
    IDX --> REPO
    IDX --> LLM["LLM"]
    CHAT["Chat"] --> IDX
    CHAT --> CA["Context Assembly"]
    CHAT --> CIT["Citations"]
    CHAT --> LLM
    CA --> CHAT
    CA --> CIT
    CA --> IDX
    LLM --> CHAT
    LLM --> IDX
    CIT --> WS["Workspace"]
    WS --> REPO
    WS --> IDX
    EDIT["Editing"] --> CHAT
    EDIT --> IDX
    EDIT --> WS
    REV["Review"] --> CHAT
    REV --> CIT
    REV --> LLM
    REV --> GRAPH["Graph"]
    WS --> GRAPH
```

## Allowed Dependencies

| Subsystem | Folder | May Depend On |
|-----------|--------|--------------|
| Core | `core/` (configuration, logging, security, storage, tokens) | (nothing — foundational) |
| Repository | `repository/` | Core |
| Indexing | `indexing/`, except the retrieval files | Repository, LLM (`locality.py`), Core |
| Retrieval | `indexing/retrieval_service.py`, `indexing/retrieval_models.py` | Repository models, and Indexing's exceptions, embedding provider and vector stores |
| LLM | `llm/` | Chat (provider interface, models, exceptions and the Ollama provider), Indexing (embedding providers, models and exceptions), Core |
| Workspace | `workspace/` | Repository (ignore rules), Indexing (retrieval, and the freshness model), Graph (the Python reader), Core |
| Citations | `citations/` | Workspace |
| Context Assembly | `context_assembly/` | Chat models, Citations, Indexing's retrieval models, Core |
| Chat | `chat/` | Retrieval, Indexing's `models.py`, Context Assembly, Citations, LLM (`locality.py`), Core |
| Editing | `editing/` | Chat (provider and models), Workspace, Indexing's exceptions, Core |
| Project Management | `projects/` | Repository, Indexing, Core |
| Review | `review/` | Chat (provider, models and exceptions), Citations, LLM, Graph, Core. Everything but Graph and Core is imported by `review/opinion/` only |
| Graph | `graph/` | Core. It may also use Repository, but does not so far |
| System | `system/` | Core |
| Dependency Injection | `dependencies/` | Any subsystem: it builds the services |
| API, MCP server, `rip` command | `api/` and `main.py`, `mcp_server/`, `cli.py` | Any subsystem. Only these, never the subsystems, import Dependency Injection |
| Frontend | `frontend/` | Backend API |

**Circular imports between folders.** Chat and Context Assembly import each other, and so do Chat and LLM, and LLM and Indexing. They work because each side imports a different file of the other: Context Assembly needs only Chat's models, for example.

## Forbidden Dependencies

> [!WARNING] The following dependencies must never exist.

- Chat → `indexing/indexer.py` or `indexing/service.py` (chat never indexes; it may use the retrieval files and `models.py` in the same folder)
- Retrieval → `indexing/indexer.py` or `indexing/service.py` (retrieval never indexes)
- `indexing/indexer.py` or `indexing/service.py` → `indexing/retrieval_service.py` (indexing never searches)
- Repository → anything but Core (repository is foundational)
- Storage (`core/storage/`) → anything outside Core (storage never interprets data)
- Graph → anything but Repository and Core
- Frontend `components/ui/` → `features/` (features use the UI components, never the other way round)
