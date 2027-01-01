"""``file_graph`` and ``find_usages``, asked about this repository itself."""

from pathlib import Path
from unittest.mock import MagicMock

import pytest
from mcp import Client

from app.graph.service import CodeGraphService
from app.graph.wording import MAY_BE_INCOMPLETE
from app.indexing.service import IndexingService
from app.mcp_server.server import build_server
from app.workspace.service import RepositoryWorkspace
from app.workspace.symbols import PythonSymbolExtractor

REPOSITORY = Path(__file__).resolve().parents[3]
CHAT = "backend/app/chat/service.py"


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


def _client(graph: CodeGraphService | None) -> Client:
    return Client(
        build_server(
            # Not ``open``: that would need this checkout to be registered.
            workspace=RepositoryWorkspace(
                REPOSITORY, MagicMock(), PythonSymbolExtractor()
            ),
            indexing_service=MagicMock(spec=IndexingService),
            code_graph=graph,
        ),
    )


@pytest.mark.anyio
async def test_the_tools_answer_about_this_repository() -> None:
    async with _client(CodeGraphService(seconds=100)) as client:
        tools = {tool.name: tool for tool in (await client.list_tools()).tools}
        file = await client.call_tool("file_graph", {"path": CHAT})
        usages = await client.call_tool(
            "find_usages", {"path": CHAT, "name": "ChatService"}
        )
        unknown = await client.call_tool("find_usages", {"path": CHAT, "name": "Gone"})
        missing = await client.call_tool("file_graph", {"path": "backend/gone.py"})

    for name in ("file_graph", "find_usages"):
        annotations = tools[name].annotations
        assert annotations is not None
        assert annotations.read_only_hint is True
        assert annotations.open_world_hint is False
        assert "may be incomplete" in (tools[name].description or "")

    data = file.structured_content
    assert data["complete"] is True and data["name"] is None
    assert data["reading"] is False
    assert usages.structured_content["reading"] is False
    assert data["note"] == MAY_BE_INCOMPLETE
    assert "ChatService.chat" in data["definitions"]
    assert "backend/app/citations/checker.py" in {place["path"] for place in data["uses"]}

    used_by = {place["path"]: place for place in usages.structured_content["used_by"]}
    assert "ChatService" in used_by["backend/app/dependencies/providers.py"]["names"]
    assert used_by["backend/tests/chat/test_service.py"]["is_test"] is True

    assert unknown.is_error and "Gone" in unknown.content[0].text
    assert missing.is_error and "File not found" in missing.content[0].text


@pytest.mark.anyio
async def test_the_tools_are_absent_without_a_graph_service() -> None:
    async with _client(None) as client:
        names = {tool.name for tool in (await client.list_tools()).tools}

    assert names.isdisjoint({"file_graph", "find_usages"})
