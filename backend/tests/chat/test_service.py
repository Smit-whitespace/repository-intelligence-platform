"""Tests for chat orchestration service."""

from collections.abc import Iterator
from collections.abc import Sequence
from pathlib import Path

from app.chat.models import (
    ChatChunk,
    ChatMessage,
    ChatPrompt,
    ChatRequest,
    ChatResponse,
    ChatRole,
)
from app.chat.providers import ChatProvider
from app.chat.service import ChatService
from app.citations.checker import CitationChecker
from app.citations.models import AnswerCitations, ClaimStatus, Excerpt, UnverifiedReason
from app.context_assembly.models import (
    ContextAssemblyRequest,
    ContextAssemblyResponse,
)
from app.context_assembly.providers import (
    ContextAssembly,
)
from app.indexing.models import (
    EmbeddingVector,
    IndexedChunk,
)
from app.indexing.providers import EmbeddingProvider
from app.indexing.retrieval_models import (
    SearchHit,
)
from app.indexing.retrieval_service import (
    RetrievalService,
)
from app.indexing.store_resolver import StaticVectorStoreResolver
from app.indexing.stores import VectorStore
from app.workspace.service import RepositoryWorkspace
from app.repository.models import (
    ChunkBoundary,
    RepositoryChunkMetadata,
)


class FakeEmbeddingProvider(
    EmbeddingProvider,
):
    """Fake embedding provider."""

    def embed(
        self,
        texts: Sequence[str],
    ) -> list[EmbeddingVector]:
        """Return deterministic embeddings."""

        return [
            EmbeddingVector(
                values=[1.0],
            )
            for _ in texts
        ]


class FakeVectorStore(
    VectorStore,
):
    """Fake vector store."""

    def add(
        self,
        chunks: Sequence[IndexedChunk],
    ) -> None:
        """Store indexed chunks."""

    def search(
        self,
        query_embedding: EmbeddingVector,
        limit: int = 10,
        where: dict | None = None,
    ) -> list[SearchHit]:
        """Return deterministic search hits."""

        metadata = RepositoryChunkMetadata(
            relative_path=Path(
                "main.py",
            ),
            language="Python",
            mime_type="text/x-python",
            sha256="abc",
        )

        boundary = ChunkBoundary(
            start_line=1,
            end_line=1,
        )

        return [
            SearchHit(
                chunk_id="chunk-1",
                content="print('hello')",
                metadata=metadata,
                boundary=boundary,
                vector_score=0.9,
            ),
        ]

    def delete(
        self,
        chunk_ids: Sequence[str],
    ) -> None:
        """Delete indexed chunks."""

    def get_chunk_ids(
        self,
        where: dict | None = None,
    ) -> list[str]:
        """Return ids of chunks matching the filter."""

        return []

    def clear(
        self,
    ) -> None:
        """Clear indexed chunks."""


class FakeContextAssembly(
    ContextAssembly,
):
    """Fake Context Assembly."""

    def __init__(
        self,
    ) -> None:
        """Initialize fake Context Assembly."""

        self.called = False

        self.excerpts = [
            Excerpt(
                label="E1",
                path="main.py",
                start_line=1,
                end_line=1,
                text="print('hello')",
            ),
        ]

        self.request: (
            ContextAssemblyRequest
            | None
        ) = None

    def assemble(
        self,
        request: ContextAssemblyRequest,
    ) -> ContextAssemblyResponse:
        """Return deterministic prompt."""

        self.called = True

        self.request = request

        return ContextAssemblyResponse(
            prompt=ChatPrompt(
                messages=[
                    ChatMessage(
                        role=ChatRole.USER,
                        content=request.query,
                    ),
                ],
            ),
            excerpts=self.excerpts,
        )


class FakeChatProvider(
    ChatProvider,
):
    """Fake chat provider."""

    def __init__(
        self,
    ) -> None:
        """Initialize fake chat provider."""

        self.generate_called = False

        self.stream_called = False

        self.prompt: ChatPrompt | None = (
            None
        )

        self.answer = "Hello!"

        self.pieces = ["Hello", "!"]

    def generate(
        self,
        prompt: ChatPrompt,
    ) -> ChatResponse:
        """Return deterministic response."""

        self.generate_called = True

        self.prompt = prompt

        return ChatResponse(
            content=self.answer,
        )

    def stream(
        self,
        prompt: ChatPrompt,
    ) -> Iterator[ChatChunk]:
        """Return deterministic stream."""

        self.stream_called = True

        self.prompt = prompt

        for index, piece in enumerate(self.pieces):
            yield ChatChunk(
                content=piece,
                is_final=index == len(self.pieces) - 1,
            )


class FakeCitationChecker(CitationChecker):
    """Records what it was asked and returns a fixed result, or fails."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, Sequence[Excerpt], str | None]] = []

        self.fail = False

        self.result = AnswerCitations(claims=[], excerpts={})

    def check(
        self,
        answer: str,
        excerpts: Sequence[Excerpt],
        root_directory: str | None,
    ) -> AnswerCitations:
        self.calls.append((answer, excerpts, root_directory))

        if self.fail:
            raise RuntimeError("the check broke")

        return self.result


def create_chat_service(
    citation_checker: CitationChecker | None = None,
) -> tuple[
    ChatService,
    FakeContextAssembly,
    FakeChatProvider,
]:
    """Create a chat service with fake dependencies."""

    retrieval_service = RetrievalService(
        embedding_provider=FakeEmbeddingProvider(),
        vector_store_resolver=StaticVectorStoreResolver(
            FakeVectorStore(),
        ),
    )

    context_assembly = (
        FakeContextAssembly()
    )

    chat_provider = FakeChatProvider()

    service = ChatService(
        retrieval_service=retrieval_service,
        context_assembly=context_assembly,
        chat_provider=chat_provider,
        citation_checker=citation_checker or FakeCitationChecker(),
    )

    return (
        service,
        context_assembly,
        chat_provider,
    )


def test_chat() -> None:
    """Chat should orchestrate all collaborators."""

    (
        service,
        context_assembly,
        chat_provider,
    ) = create_chat_service()

    response = service.chat(
        ChatRequest(
            query="What does main.py do?",
        ),
    )

    assert (
        response.content
        == "Hello!"
    )

    assert (
        context_assembly.called
    )

    assert (
        context_assembly.request
        is not None
    )

    assert (
        context_assembly.request.query
        == "What does main.py do?"
    )

    assert (
        chat_provider.generate_called
    )

    assert (
        chat_provider.prompt
        is not None
    )

    assert (
        chat_provider.prompt.messages[
            0
        ].content
        == "What does main.py do?"
    )


def test_stream() -> None:
    """Streaming chat should orchestrate all collaborators."""

    (
        service,
        context_assembly,
        chat_provider,
    ) = create_chat_service()

    chunks = list(
        service.stream(
            ChatRequest(
                query="Explain the repository.",
            ),
        )
    )

    assert len(
        chunks,
    ) == 3

    assert (
        chunks[0].content
        == "Hello"
    )

    assert (
        chunks[1].is_final
    )

    assert (
        context_assembly.called
    )

    assert (
        context_assembly.request
        is not None
    )

    assert (
        context_assembly.request.query
        == "Explain the repository."
    )

    assert (
        chat_provider.stream_called
    )

    assert (
        chat_provider.prompt
        is not None
    )

    assert (
        chat_provider.prompt.messages[
            0
        ].content
        == "Explain the repository."
    )

def test_stream_ends_with_citations() -> None:
    """The provider's chunks pass through, then one empty final chunk carries the check."""

    checker = FakeCitationChecker()

    service, context_assembly, chat_provider = create_chat_service(checker)

    chunks = list(
        service.stream(
            ChatRequest(
                query="Explain the repository.",
                root_directory="/project",
            ),
        ),
    )

    assert [chunk.content for chunk in chunks] == ["Hello", "!", ""]

    assert chunks[-1].is_final

    assert chunks[-1].citations is checker.result

    assert all(chunk.citations is None for chunk in chunks[:-1])

    # The checker got the whole answer, the excerpts the model was given and the root.
    assert checker.calls == [("Hello!", context_assembly.excerpts, "/project")]


def test_stream_checks_the_answer_with_normalised_line_endings() -> None:
    checker = FakeCitationChecker()

    service, _, chat_provider = create_chat_service(checker)

    chat_provider.pieces = ["a\r", "\nb\rc"]

    list(service.stream(ChatRequest(query="q")))

    assert checker.calls[0][0] == "a\nb\nc"


def test_empty_answer_has_no_citations() -> None:
    checker = FakeCitationChecker()

    service, _, chat_provider = create_chat_service(checker)

    chat_provider.pieces = []

    assert list(service.stream(ChatRequest(query="q"))) == []

    chat_provider.answer = " \n"

    assert service.chat(ChatRequest(query="q")).citations is None

    assert checker.calls == []


def test_chat_returns_citations() -> None:
    checker = FakeCitationChecker()

    service, context_assembly, chat_provider = create_chat_service(checker)

    chat_provider.answer = "one\r\ntwo\rthree"

    response = service.chat(ChatRequest(query="q", root_directory="/project"))

    assert response.content == "one\ntwo\nthree"

    assert response.citations is checker.result

    assert checker.calls == [("one\ntwo\nthree", context_assembly.excerpts, "/project")]


def test_a_failing_check_keeps_the_answer() -> None:
    checker = FakeCitationChecker()

    checker.fail = True

    service, _, _ = create_chat_service(checker)

    response = service.chat(ChatRequest(query="q"))

    assert response.content == "Hello!"

    assert response.citations is None

    chunks = list(service.stream(ChatRequest(query="q")))

    assert [chunk.content for chunk in chunks] == ["Hello", "!"]

    assert all(chunk.citations is None for chunk in chunks)


def test_without_a_root_directory_a_claim_is_unverified_and_missing() -> None:
    def refuse(root: str | Path) -> RepositoryWorkspace:
        raise AssertionError("nothing should be opened")

    service, _, chat_provider = create_chat_service(CitationChecker(refuse))

    chat_provider.answer = "`main` prints a greeting."

    citations = service.chat(ChatRequest(query="q")).citations

    assert citations is not None

    assert citations.claims[0].status == ClaimStatus.UNVERIFIED

    assert citations.claims[0].reason == UnverifiedReason.MISSING
