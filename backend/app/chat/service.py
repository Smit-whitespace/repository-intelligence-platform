"""Chat orchestration service."""

import logging
import re
from collections.abc import Iterator

from app.chat.models import (
    ChatChunk,
    ChatRequest,
    ChatResponse,
)
from app.chat.providers import ChatProvider
from app.citations.checker import CitationChecker
from app.citations.models import AnswerCitations
from app.context_assembly.models import (
    ContextAssemblyRequest,
    ContextAssemblyResponse,
)
from app.context_assembly.providers import (
    ContextAssembly,
)
from app.indexing.retrieval_models import (
    SearchQuery,
)
from app.indexing.retrieval_service import (
    RetrievalService,
)

logger = logging.getLogger(__name__)

_LINE_ENDINGS = re.compile(r"\r\n?")


class ChatService:
    """Repository-aware chat orchestration."""

    def __init__(
        self,
        retrieval_service: RetrievalService,
        context_assembly: ContextAssembly,
        chat_provider: ChatProvider,
        citation_checker: CitationChecker,
    ) -> None:
        """Initialize the chat service.

        The checker is required, so no answer can go out unchecked by accident.
        """

        self._retrieval_service = (
            retrieval_service
        )

        self._context_assembly = (
            context_assembly
        )

        self._chat_provider = (
            chat_provider
        )

        self._citation_checker = (
            citation_checker
        )

    def chat(
        self,
        request: ChatRequest,
    ) -> ChatResponse:
        """Generate a repository-aware chat response."""

        context = self._assemble(
            request,
        )

        response = self._chat_provider.generate(
            context.prompt,
        )

        content = _LINE_ENDINGS.sub(
            "\n",
            response.content,
        )

        return ChatResponse(
            content=content,
            citations=self._check(
                content,
                context,
                request,
            ),
        )

    def stream(
        self,
        request: ChatRequest,
    ) -> Iterator[ChatChunk]:
        """Stream a repository-aware chat response.

        The provider's chunks pass through as they are. Once they have all
        been sent, one last chunk without text carries the citation check.
        """

        # Searching happens now, not on the first chunk, so a search error is
        # raised to the caller the way it was before the check existed.
        context = self._assemble(
            request,
        )

        return self._stream_checked(
            context,
            request,
        )

    def _stream_checked(
        self,
        context: ContextAssemblyResponse,
        request: ChatRequest,
    ) -> Iterator[ChatChunk]:
        parts: list[str] = []

        for chunk in self._chat_provider.stream(
            context.prompt,
        ):
            parts.append(
                chunk.content,
            )

            yield chunk

        answer = _LINE_ENDINGS.sub(
            "\n",
            "".join(parts),
        )

        citations = self._check(
            answer,
            context,
            request,
        )

        if citations is not None:
            yield ChatChunk(
                content="",
                is_final=True,
                citations=citations,
            )

    def _assemble(
        self,
        request: ChatRequest,
    ) -> ContextAssemblyResponse:
        """Search the project and build the prompt and its labelled excerpts."""

        search_response = (
            self._retrieval_service.search(
                SearchQuery(
                    query=request.query,
                    root_directory=request.root_directory,
                ),
            )
        )

        return self._context_assembly.assemble(
            ContextAssemblyRequest(
                query=request.query,
                results=search_response.results,
            ),
        )

    def _check(
        self,
        answer: str,
        context: ContextAssemblyResponse,
        request: ChatRequest,
    ) -> AnswerCitations | None:
        """Check the answer's citations; None for an empty answer or a failed check.

        A failed check must not cost the user the answer, which may already be
        on screen. No result means "not checked", and the app says so.
        """

        if not answer.strip():
            return None

        try:
            return self._citation_checker.check(
                answer,
                context.excerpts,
                request.root_directory,
            )

        except Exception:
            logger.exception(
                "Citation check failed for %s",
                request.root_directory,
            )

            return None
