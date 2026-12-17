"""Tests for chat API endpoints."""

from fastapi.testclient import TestClient

from app.chat.models import (
    ChatRequest,
    ChatResponse,
)
from app.citations.models import AnswerCitations, CitationStatus, CitedExcerpt
from app.dependencies.providers import (
    get_chat_service,
)
from app.main import app


class FakeChatService:
    """Fake chat service."""

    def __init__(
        self,
    ) -> None:
        """Initialize the fake chat service."""

        self.request: ChatRequest | None = (
            None
        )

    def chat(
        self,
        request: ChatRequest,
    ) -> ChatResponse:
        """Return a deterministic response."""

        self.request = request

        return ChatResponse(
            content="Hello from test.",
        )


def test_chat() -> None:
    """Chat endpoint should return a response."""

    fake_service = FakeChatService()

    app.dependency_overrides[
        get_chat_service
    ] = lambda: fake_service

    client = TestClient(
        app,
    )

    response = client.post(
        "/api/v1/chat",
        json={
            "query": "Explain main.py",
        },
    )

    app.dependency_overrides.clear()

    assert (
        response.status_code
        == 200
    )

    assert response.json()["content"] == "Hello from test."

    assert (
        fake_service.request
        is not None
    )

    assert (
        fake_service.request.query
        == "Explain main.py"
    )

class CitingChatService(FakeChatService):
    """Fake chat service whose answer carries a citation check."""

    def chat(
        self,
        request: ChatRequest,
    ) -> ChatResponse:
        return ChatResponse(
            content="`run` starts it [E1].",
            citations=AnswerCitations(
                claims=[],
                excerpts={
                    "E1": CitedExcerpt(
                        path="a.py",
                        start_line=4,
                        end_line=5,
                        status=CitationStatus.STALE,
                    ),
                },
            ),
        )


def test_chat_returns_citations() -> None:
    """The check of the answer's citations is part of the response."""

    app.dependency_overrides[get_chat_service] = lambda: CitingChatService()

    response = TestClient(app).post("/api/v1/chat", json={"query": "Explain main.py"})

    app.dependency_overrides.clear()

    assert response.status_code == 200

    assert response.json()["citations"] == {
        "claims": [],
        "excerpts": {
            "E1": {"path": "a.py", "start_line": 4, "end_line": 5, "status": "stale"},
        },
        "shown": [],
    }


def test_chat_without_a_check_has_null_citations() -> None:
    """An unchecked answer says so rather than claiming nothing is cited."""

    app.dependency_overrides[get_chat_service] = lambda: FakeChatService()

    response = TestClient(app).post("/api/v1/chat", json={"query": "Explain main.py"})

    app.dependency_overrides.clear()

    assert response.json()["citations"] is None
