"""Tests for the MCP server.

In-process tests drive the real ``MCPServer`` through the SDK's own
``Client``. The stdio tests launch ``python -m app.mcp_server`` as a
subprocess, exactly as Claude Code or another MCP client does, which
also proves nothing but protocol messages reaches stdout.
"""

import os
import re
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from mcp import Client, StdioServerParameters

from app.chat.exceptions import ChatProviderError
from app.chat.models import ChatRequest, ChatResponse
from app.chat.service import ChatService
from app.citations.models import (
    AnswerCitations,
    CitationStatus,
    CitedExcerpt,
    Claim,
    ClaimStatus,
)
from app.core.storage.locations import (
    is_registered_project,
    project_chroma_directory,
    project_metadata_path,
)
from app.indexing.exceptions import IndexingBusyError
from app.indexing.freshness import IndexFreshness
from app.indexing.models import (
    FreshnessResult,
    FreshnessState,
    IndexingResult,
    IndexStatus,
)
from app.indexing.service import IndexingService
from app.llm.exceptions import ModelConfigurationError
from app.mcp_server.server import EditingMode, build_server
from app.workspace.service import RepositoryWorkspace
from app.workspace.symbols import PythonSymbolExtractor

BACKEND_DIRECTORY = Path(__file__).resolve().parents[2]

EXPECTED_TOOLS = {
    "read_file",
    "list_tree",
    "search_text",
    "find_symbols",
    "search_semantic",
    "index_status",
    "reindex",
}


# Present only when the server is given a chat service (``__main__`` does).
CHAT_TOOLS = {
    "answer_question",
}


# Present only when the server is given a review model (``__main__`` does).
REVIEW_TOOLS = {
    "review_staged_changes",
}


# Present only when the server is given a code graph (``__main__`` does).
GRAPH_TOOLS = {
    "file_graph",
    "find_usages",
}


PROPOSE_TOOLS = {
    "propose_edit",
    "get_proposal",
    "list_proposals",
}

APPLY_TOOLS = {
    "apply_proposal",
    "rollback_proposal",
}


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


def _register(
    root: Path,
) -> Path:
    metadata_path = project_metadata_path(
        root,
    )

    metadata_path.parent.mkdir(
        parents=True,
        exist_ok=True,
    )

    metadata_path.write_bytes(
        b"{}",
    )

    return root


@pytest.fixture
def project(
    tmp_path: Path,
) -> Path:
    root = _register(
        tmp_path / "repo",
    )

    (root / "app.py").write_bytes(
        b"class Service:\n    def run(self):\n        return 'TODO'\n",
    )

    (root / ".env").write_bytes(
        b"API_KEY=TODO\n",
    )

    return root


@pytest.fixture
def indexing() -> MagicMock:
    service = MagicMock(
        spec=IndexingService,
    )

    service.status.return_value = IndexStatus(
        indexed=False,
        configured_embedding_model="ollama:nomic-embed-text",
        compatible=False,
    )

    service.index_repository.return_value = IndexingResult(
        scanned_files=1,
        indexed_files=1,
        indexed_chunks=1,
        skipped_files=0,
        failed_files=0,
    )

    return service


@pytest.fixture
def client(
    project: Path,
    indexing: MagicMock,
) -> Client:
    workspace = RepositoryWorkspace.open(
        root_directory=project,
        retrieval_service=MagicMock(),
        symbol_extractor=PythonSymbolExtractor(),
    )

    return Client(
        build_server(
            workspace=workspace,
            indexing_service=indexing,
        ),
    )


# --- In-process ----------------------------------------------------------


@pytest.mark.anyio
async def test_lists_all_tools_with_annotations_and_schemas(
    client: Client,
) -> None:
    async with client:
        tools = {
            tool.name: tool
            for tool in (await client.list_tools()).tools
        }

    assert set(tools) == EXPECTED_TOOLS

    for name, tool in tools.items():
        assert tool.description, name

        assert tool.output_schema is not None, name

        assert tool.annotations is not None

        assert tool.annotations.read_only_hint is (name != "reindex")

        # Only the answer can send repository code to an outside model.
        assert tool.annotations.open_world_hint is (name == "answer_question"), name


@pytest.mark.anyio
async def test_server_sends_usage_instructions(
    client: Client,
) -> None:
    async with client:
        instructions = client.instructions or ""

    assert "relative to the repository root" in instructions


@pytest.mark.anyio
async def test_tools_return_structured_results(
    client: Client,
) -> None:
    async with client:
        read = await client.call_tool(
            "read_file",
            {
                "path": "app.py",
                "start_line": 2,
                "end_line": 2,
            },
        )

        symbols = await client.call_tool(
            "find_symbols",
            {
                "query": "Service.run",
            },
        )

        text = await client.call_tool(
            "search_text",
            {
                "query": "TODO",
            },
        )

        tree = await client.call_tool(
            "list_tree",
            {},
        )

    assert not read.is_error

    assert read.structured_content["content"] == "    def run(self):\n"

    assert symbols.structured_content["symbols"][0]["kind"] == "method"

    # .env is a secret-like file, so only app.py matches.
    assert [
        match["path"]
        for match in text.structured_content["matches"]
    ] == [
        "app.py",
    ]

    assert "app.py" in [
        entry["path"]
        for entry in tree.structured_content["entries"]
    ]


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("path", "message"),
    [
        ("../outside.txt", "outside the repository"),
        (".git/config", "protected directory"),
        (".env", "secrets"),
        ("missing.py", "File not found"),
    ],
)
async def test_domain_errors_become_tool_errors_with_the_message(
    client: Client,
    path: str,
    message: str,
) -> None:
    async with client:
        result = await client.call_tool(
            "read_file",
            {
                "path": path,
            },
        )

    assert result.is_error

    assert message in result.content[0].text


@pytest.mark.anyio
async def test_index_tools_use_the_bound_root(
    client: Client,
    project: Path,
    indexing: MagicMock,
) -> None:
    async with client:
        status = await client.call_tool(
            "index_status",
            {},
        )

        reindex = await client.call_tool(
            "reindex",
            {},
        )

    assert status.structured_content["indexed"] is False

    assert reindex.structured_content["indexed_files"] == 1

    indexing.status.assert_called_once_with(
        project,
    )

    indexing.index_repository.assert_called_once_with(
        project,
    )


def _freshness(
    project: Path,
    state: FreshnessState,
) -> tuple[MagicMock, Client, MagicMock]:
    index_freshness = MagicMock(
        spec=IndexFreshness,
    )

    index_freshness.refresh.return_value = FreshnessResult(
        state=state,
        changed_files=1,
        updated_files=1,
    )

    index_freshness.status.return_value = FreshnessResult(
        state=FreshnessState.STALE,
        changed_files=2,
        pending_files=2,
    )

    retrieval = MagicMock()

    retrieval.search.return_value = MagicMock(
        results=[],
    )

    workspace = RepositoryWorkspace.open(
        root_directory=project,
        retrieval_service=retrieval,
        symbol_extractor=PythonSymbolExtractor(),
    )

    indexing = MagicMock(
        spec=IndexingService,
    )

    indexing.status.return_value = IndexStatus(
        indexed=True,
        configured_embedding_model="ollama:nomic-embed-text",
        compatible=True,
    )

    return (
        index_freshness,
        Client(
            build_server(
                workspace=workspace,
                indexing_service=indexing,
                index_freshness=index_freshness,
            ),
        ),
        retrieval,
    )


@pytest.mark.anyio
async def test_mcp_search_semantic_refreshes_first(
    project: Path,
) -> None:
    index_freshness, client, retrieval = _freshness(
        project,
        FreshnessState.UPDATED,
    )

    # The workspace only searches a project that has an index directory.
    project_chroma_directory(
        project,
    ).mkdir(
        parents=True,
    )

    calls: list[str] = []

    index_freshness.refresh.side_effect = lambda root: (
        calls.append("refresh")
        or FreshnessResult(state=FreshnessState.UPDATED, updated_files=1)
    )

    retrieval.search.side_effect = lambda query: (
        calls.append("search") or MagicMock(results=[])
    )

    async with client:
        result = await client.call_tool(
            "search_semantic",
            {
                "query": "where",
            },
        )

    assert not result.is_error

    assert calls == ["refresh", "search"]

    index_freshness.refresh.assert_called_once_with(
        project,
    )

    assert result.structured_content["index"]["state"] == "updated"


@pytest.mark.anyio
async def test_mcp_index_status_includes_freshness(
    project: Path,
) -> None:
    index_freshness, client, _ = _freshness(
        project,
        FreshnessState.UPDATED,
    )

    async with client:
        result = await client.call_tool(
            "index_status",
            {},
        )

    assert result.structured_content["indexed"] is True

    assert result.structured_content["freshness"]["state"] == "stale"

    index_freshness.status.assert_called_once_with(
        project,
    )

    index_freshness.refresh.assert_not_called()


@pytest.mark.anyio
async def test_reindex_reports_a_busy_index_as_a_tool_error(
    client: Client,
    indexing: MagicMock,
) -> None:
    indexing.index_repository.side_effect = IndexingBusyError(
        "Another index update is running for this project; try again shortly.",
    )

    async with client:
        result = await client.call_tool(
            "reindex",
            {},
        )

    assert result.is_error

    assert "Another index update is running" in result.content[0].text


# --- answer_question -----------------------------------------------------


def _answering_client(
    project: Path,
    chat_service: MagicMock | None = None,
    chat_service_factory: Callable[[], ChatService] | None = None,
    index_freshness: IndexFreshness | None = None,
) -> Client:
    workspace = RepositoryWorkspace.open(
        root_directory=project,
        retrieval_service=MagicMock(),
        symbol_extractor=PythonSymbolExtractor(),
    )

    return Client(
        build_server(
            workspace=workspace,
            indexing_service=MagicMock(spec=IndexingService),
            index_freshness=index_freshness,
            chat_service=(
                chat_service_factory
                if chat_service_factory is not None
                else (lambda: chat_service)
            ),
        ),
    )


def _cited_response() -> ChatResponse:
    return ChatResponse(
        content="Run is defined here [E1].",
        citations=AnswerCitations(
            claims=[
                Claim(
                    text="Run is defined here [E1].",
                    status=ClaimStatus.CITED,
                    labels=["E1"],
                ),
            ],
            excerpts={
                "E1": CitedExcerpt(
                    path="a.py",
                    start_line=1,
                    end_line=3,
                    status=CitationStatus.VALID,
                ),
            },
        ),
    )


@pytest.mark.anyio
async def test_answer_question_returns_paths_and_claims(
    project: Path,
) -> None:
    chat = MagicMock(spec=ChatService)

    chat.chat.return_value = _cited_response()

    async with _answering_client(project, chat) as client:
        tools = {
            tool.name: tool
            for tool in (await client.list_tools()).tools
        }

        result = await client.call_tool(
            "answer_question",
            {
                "question": "Where is run defined?",
            },
        )

    assert not result.is_error

    assert result.structured_content["answer"] == "Run is defined here [a.py:1-3]."

    claim = result.structured_content["citations"]["claims"][0]

    assert claim["status"] == "cited"

    assert result.structured_content["citations"]["excerpts"]["E1"]["path"] == "a.py"

    chat.chat.assert_called_once_with(
        ChatRequest(
            query="Where is run defined?",
            root_directory=str(project),
        ),
    )

    annotations = tools["answer_question"].annotations

    assert annotations is not None and annotations.read_only_hint
    # A hosted chat model receives the retrieved code, so the tool reaches outside RIP.
    assert annotations.open_world_hint is True

    description = tools["answer_question"].description or ""

    assert "cited" in description

    # The status value "unverified" is quoted; the claim itself is only "cited".
    assert not re.search(r"(?<![a-z])verified(?![a-z])", description.lower())


@pytest.mark.anyio
async def test_answer_question_without_a_check_has_no_citations(
    project: Path,
) -> None:
    chat = MagicMock(spec=ChatService)

    chat.chat.return_value = ChatResponse(content="No idea.")

    async with _answering_client(project, chat) as client:
        result = await client.call_tool(
            "answer_question",
            {
                "question": "Anything?",
            },
        )

    assert result.structured_content["answer"] == "No idea."

    assert result.structured_content["citations"] is None


@pytest.mark.anyio
async def test_answer_question_refreshes_first(
    project: Path,
) -> None:
    index_freshness = MagicMock(spec=IndexFreshness)

    calls: list[str] = []

    index_freshness.refresh.side_effect = lambda root: (
        calls.append("refresh")
        or FreshnessResult(state=FreshnessState.UPDATED, updated_files=1)
    )

    chat = MagicMock(spec=ChatService)

    chat.chat.side_effect = lambda request: (
        calls.append("chat") or ChatResponse(content="Done.")
    )

    async with _answering_client(
        project,
        chat,
        index_freshness=index_freshness,
    ) as client:
        result = await client.call_tool(
            "answer_question",
            {
                "question": "Where?",
            },
        )

    assert not result.is_error

    assert calls == ["refresh", "chat"]

    index_freshness.refresh.assert_called_once_with(project)

    assert result.structured_content["index"]["state"] == "updated"


@pytest.mark.anyio
async def test_answer_question_uses_the_current_chat_service(
    project: Path,
) -> None:
    services = [MagicMock(spec=ChatService), MagicMock(spec=ChatService)]

    for index, service in enumerate(services):
        service.chat.return_value = ChatResponse(content=f"answer {index}")

    handed_out = iter(services)

    async with _answering_client(
        project,
        chat_service_factory=lambda: next(handed_out),
    ) as client:
        first = await client.call_tool("answer_question", {"question": "one"})

        second = await client.call_tool("answer_question", {"question": "two"})

    assert first.structured_content["answer"] == "answer 0"

    assert second.structured_content["answer"] == "answer 1"


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("error", "message"),
    [
        (ChatProviderError("Ollama is not reachable."), "Ollama is not reachable."),
        (
            ModelConfigurationError("Set RIP_CHAT_MODEL."),
            "Set RIP_CHAT_MODEL.",
        ),
    ],
)
async def test_answer_question_errors_are_tool_errors(
    project: Path,
    error: Exception,
    message: str,
) -> None:
    chat = MagicMock(spec=ChatService)

    chat.chat.side_effect = error

    async with _answering_client(project, chat) as client:
        result = await client.call_tool(
            "answer_question",
            {
                "question": "Where?",
            },
        )

    assert result.is_error

    assert message in result.content[0].text


@pytest.mark.anyio
async def test_answer_question_reports_a_model_that_cannot_be_built(
    project: Path,
) -> None:
    def unavailable() -> ChatService:
        raise ModelConfigurationError("No chat model is configured.")

    async with _answering_client(
        project,
        chat_service_factory=unavailable,
    ) as client:
        result = await client.call_tool(
            "answer_question",
            {
                "question": "Where?",
            },
        )

    assert result.is_error

    assert "No chat model is configured." in result.content[0].text


@pytest.mark.anyio
async def test_answer_question_rejects_a_blank_question(
    project: Path,
) -> None:
    chat = MagicMock(spec=ChatService)

    async with _answering_client(project, chat) as client:
        result = await client.call_tool(
            "answer_question",
            {
                "question": "   ",
            },
        )

    assert result.is_error

    assert "Ask a question." in result.content[0].text

    chat.chat.assert_not_called()


# --- Real stdio subprocess -----------------------------------------------


def _server_parameters(
    root: Path,
    extra_env: dict[str, str] | None = None,
) -> StdioServerParameters:
    return StdioServerParameters(
        command=sys.executable,
        args=[
            "-m",
            "app.mcp_server",
            "--root",
            str(
                root,
            ),
        ],
        cwd=str(
            BACKEND_DIRECTORY,
        ),
        env={
            "PYTHONPATH": str(
                BACKEND_DIRECTORY,
            ),
            "RIP_LOGGING_LEVEL": "WARNING",
            # The server is a separate process: without these it would use
            # (and move) the developer's real ~/.rip, as conftest.py
            # prevents for everything in-process.
            **{
                name: os.environ[name]
                for name in (
                    "RIP_MODEL_CONFIG_PATH",
                    "RIP_INTEGRITY_KEY_PATH",
                    "RIP_API_TOKEN_PATH",
                )
            },
            "HOME": str(root.parent / "home"),
            "USERPROFILE": str(root.parent / "home"),
            **(extra_env or {}),
        },
    )


@pytest.mark.anyio
async def test_stdio_server_registers_root_and_serves_tools(
    tmp_path: Path,
) -> None:
    """The path Claude Code uses: launch, initialize, list, call."""

    root = tmp_path / "fresh-repo"

    root.mkdir()

    (root / "main.py").write_bytes(
        b"def entry_point():\n    pass\n",
    )

    assert not is_registered_project(
        root,
    )

    async with Client(
        _server_parameters(
            root,
        ),
        read_timeout_seconds=60,
    ) as stdio_client:
        tools = {
            tool.name
            for tool in (await stdio_client.list_tools()).tools
        }

        symbols = await stdio_client.call_tool(
            "find_symbols",
            {
                "query": "entry_point",
            },
        )

        status = await stdio_client.call_tool(
            "index_status",
            {},
        )

    # Started without --editing, the server is in "propose" mode.
    assert tools == (
        EXPECTED_TOOLS | CHAT_TOOLS | REVIEW_TOOLS | GRAPH_TOOLS | PROPOSE_TOOLS
    )

    assert symbols.structured_content["symbols"][0]["path"] == "main.py"

    # Starting the server registered the project, without indexing it.
    assert is_registered_project(
        root,
    )

    assert status.structured_content["indexed"] is False


def test_stdio_server_refuses_a_home_directory_root(
    tmp_path: Path,
) -> None:
    # A stand-in home: resolving storage under the real one would move
    # the developer's ~/.local_openclaw to ~/.rip.
    home = tmp_path / "home"

    home.mkdir()

    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "app.mcp_server",
            "--root",
            str(
                home,
            ),
        ],
        cwd=BACKEND_DIRECTORY,
        env={
            **os.environ,
            "HOME": str(home),
            "USERPROFILE": str(home),
        },
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )

    assert result.returncode == 2

    assert "home directory or a drive root" in result.stderr

    # Nothing but protocol may ever appear on stdout.
    assert result.stdout == ""


# --- Editing modes -------------------------------------------------------


def _editing_client(
    project: Path,
    indexing: MagicMock,
    mode: EditingMode,
) -> Client:
    from app.dependencies.providers import get_snapshot_store_factory
    from app.editing.change_applier import ChangeApplier
    from app.editing.default_provider import DefaultEditingProvider
    from app.editing.planner import EditPlanner
    from app.editing.proposal_service import ProposalService
    from app.editing.service import EditingService
    from app.editing.validation import ValidationRunner

    def open_workspace(
        root: Path,
    ) -> RepositoryWorkspace:
        return RepositoryWorkspace.open(
            root,
            MagicMock(),
            PythonSymbolExtractor(),
        )

    proposal_service = ProposalService(
        editing_service=EditingService(
            editing_provider=DefaultEditingProvider(),
            change_applier=ChangeApplier(),
            snapshot_store_factory=get_snapshot_store_factory(),
        ),
        change_applier=ChangeApplier(),
        validation_runner=ValidationRunner(),
        planner=EditPlanner(chat_provider_factory=MagicMock()),
        workspace_opener=open_workspace,
        edit_model_label=lambda: "ollama/qwen3:8b",
    )

    return Client(
        build_server(
            workspace=open_workspace(project),
            indexing_service=indexing,
            proposal_service=proposal_service,
            editing_mode=mode,
        ),
    )


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("mode", "expected"),
    [
        ("off", EXPECTED_TOOLS),
        ("propose", EXPECTED_TOOLS | PROPOSE_TOOLS),
        ("apply", EXPECTED_TOOLS | PROPOSE_TOOLS | APPLY_TOOLS),
    ],
)
async def test_editing_mode_controls_which_tools_exist(
    project: Path,
    indexing: MagicMock,
    mode: str,
    expected: set[str],
) -> None:
    async with _editing_client(
        project,
        indexing,
        EditingMode(mode),
    ) as client:
        tools = {
            tool.name: tool
            for tool in (await client.list_tools()).tools
        }

    assert set(tools) == expected

    if "apply_proposal" in tools:
        annotations = tools["apply_proposal"].annotations

        assert annotations is not None and annotations.destructive_hint


@pytest.mark.anyio
async def test_propose_mode_creates_proposals_without_writing(
    project: Path,
    indexing: MagicMock,
) -> None:
    async with _editing_client(
        project,
        indexing,
        EditingMode.PROPOSE,
    ) as client:
        result = await client.call_tool(
            "propose_edit",
            {
                "edits": [
                    {
                        "path": "app.py",
                        "search": "return 'TODO'",
                        "replace": "return 'done'",
                    },
                ],
                "description": "finish the TODO",
            },
        )

        bad = await client.call_tool(
            "propose_edit",
            {
                "edits": [
                    {
                        "path": "app.py",
                        "search": "not there",
                        "replace": "x",
                    },
                ],
                "description": "broken",
            },
        )

        apply_attempt = await client.call_tool(
            "apply_proposal",
            {
                "proposal_id": result.structured_content["proposal_id"],
            },
        )

    assert not result.is_error

    assert "+        return 'done'" in result.structured_content["diff"]

    assert b"TODO" in (project / "app.py").read_bytes()

    assert bad.is_error

    assert "was not found" in bad.content[0].text

    # The tool does not exist in propose mode.
    assert apply_attempt.is_error


@pytest.mark.anyio
async def test_agent_proposals_are_labeled_compact_and_findable(
    project: Path,
    indexing: MagicMock,
) -> None:
    async with _editing_client(
        project,
        indexing,
        EditingMode.PROPOSE,
    ) as client:
        instructions = client.instructions or ""

        proposed = await client.call_tool(
            "propose_edit",
            {
                "edits": [
                    {
                        "path": "app.py",
                        "search": "return 'TODO'",
                        "replace": "return 'done'",
                    },
                ],
                "description": "finish the TODO",
            },
        )

        listed = await client.call_tool(
            "list_proposals",
            {},
        )

        detail = await client.call_tool(
            "get_proposal",
            {
                "proposal_id": proposed.structured_content["proposal_id"],
            },
        )

    # The agent is told where the person reviews the proposal.
    assert "Editing page" in instructions

    assert str(project.resolve()) in instructions

    # Shown in the app as coming from an agent, not a generic client.
    assert proposed.structured_content["source"] == "agent"

    # A named key like every other tool, and no diffs in a listing.
    entry = listed.structured_content["proposals"][0]

    assert entry["source"] == "agent"

    assert entry["files"] == [
        {
            "path": "app.py",
            "change": "modify",
            "added_lines": 1,
            "removed_lines": 1,
        },
    ]

    assert "diff" not in entry

    # The detail carries the diff once, not once per file as well.
    assert "+        return 'done'" in detail.structured_content["diff"]

    assert "diff" not in detail.structured_content["files"][0]


@pytest.mark.anyio
async def test_apply_mode_applies_and_rolls_back(
    project: Path,
    indexing: MagicMock,
) -> None:
    original = (project / "app.py").read_bytes()

    async with _editing_client(
        project,
        indexing,
        EditingMode.APPLY,
    ) as client:
        proposal = await client.call_tool(
            "propose_edit",
            {
                "edits": [
                    {
                        "path": "app.py",
                        "search": "return 'TODO'",
                        "replace": "return 'done'",
                    },
                ],
                "description": "finish the TODO",
            },
        )

        proposal_id = proposal.structured_content["proposal_id"]

        applied = await client.call_tool(
            "apply_proposal",
            {
                "proposal_id": proposal_id,
            },
        )

        assert applied.structured_content["status"] == "applied"

        # No validation commands configured: reported, not silently skipped.
        assert applied.structured_content["validation"]["ran"] is False

        assert b"'done'" in (project / "app.py").read_bytes()

        rolled_back = await client.call_tool(
            "rollback_proposal",
            {
                "proposal_id": proposal_id,
            },
        )

    assert rolled_back.structured_content["status"] == "rolled_back"

    assert (project / "app.py").read_bytes() == original


@pytest.mark.anyio
async def test_reindex_that_fails_for_every_file_is_an_error(
    client: Client,
    indexing: MagicMock,
) -> None:
    """An agent must not think the index is current when nothing indexed."""

    from app.indexing.models import FileFailureInfo, IndexingDiagnostics

    indexing.index_repository.return_value = IndexingResult(
        scanned_files=2,
        indexed_files=0,
        indexed_chunks=0,
        skipped_files=0,
        failed_files=2,
        diagnostics=IndexingDiagnostics(
            total_files_discovered=2,
            text_files_detected=2,
            total_chunks_created=0,
            indexing_duration_ms=5,
            failed_files_details=[
                FileFailureInfo(
                    relative_path="app.py",
                    stage="indexing",
                    exception_type="EmbeddingError",
                    message="Could not reach Ollama at http://localhost:11434. Is it running?",
                ),
            ],
        ),
    )

    async with client:
        result = await client.call_tool(
            "reindex",
            {},
        )

    assert result.is_error

    text = result.content[0].text

    assert "Reindex failed for all 2 files" in text

    assert "Could not reach Ollama" in text
