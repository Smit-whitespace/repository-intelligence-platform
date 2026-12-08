"""Ollama chat provider."""

from collections.abc import Iterator

import httpx
from ollama import Client
from ollama import ResponseError

from app.chat.exceptions import ChatProviderError
from app.llm.locality import trusts_proxy_settings
from app.chat.models import (
    ChatChunk,
    ChatMessage,
    ChatPrompt,
    ChatResponse,
)
from app.chat.providers import ChatProvider
from app.chat.repetition import RepetitionGuard
from app.core.config.models import OllamaSettings
from app.core.tokens import count_tokens

MAX_OUTPUT_TOKENS = 4_096
"""The most tokens one answer may use, thinking included.

Without a cap, a model that falls into a repetition loop writes until its
context window is full: on a laptop GPU that was over an hour for one
answer. 4,096 tokens is about 3,000 words, far longer than a useful answer.
"""

CONTEXT_WINDOWS = (8_192, 16_384, 32_768, 65_536, 131_072)
"""The context sizes RIP asks Ollama for, smallest first.

A fixed set keeps the model loaded at a few known sizes instead of reloading
for every slightly different prompt.
"""

MIN_CHAT_ANSWER_TOKENS = 2_048
"""Room a chat answer is guaranteed when picking a context window."""

_TOKENS_PER_MESSAGE = 8
"""Rough cost of the chat template around each message."""


REPETITION_NOTE = (
    "\n\n_[The answer was stopped because the model was repeating itself.]_"
)
"""Appended when a looping answer is stopped."""


def truncation_note(limit: int) -> str:
    """The note appended when an answer hit its ``limit`` of tokens."""

    return f"\n\n_[The answer was cut off at the {limit:,}-token limit.]_"


def choose_window(
    prompt_tokens: int,
    min_answer_tokens: int,
) -> tuple[int, int]:
    """Pick ``(num_ctx, num_predict)`` for a prompt of ``prompt_tokens``.

    The prompt count is raised by 10% because it is only an estimate of what
    the model's own tokenizer will see. The window is the smallest one that
    leaves ``min_answer_tokens`` of room, or the largest if none does.
    """

    estimate = (prompt_tokens * 11 + 9) // 10

    window = next(
        (
            size
            for size in CONTEXT_WINDOWS
            if estimate + min_answer_tokens <= size
        ),
        CONTEXT_WINDOWS[-1],
    )

    num_predict = max(
        min(MAX_OUTPUT_TOKENS, window - estimate),
        min_answer_tokens,
    )

    return window, num_predict


class OllamaChatProvider(
    ChatProvider,
):
    """Chat provider backed by Ollama."""

    def __init__(
        self,
        settings: OllamaSettings,
        model: str | None = None,
        base_url: str | None = None,
        think: bool | None = None,
        timeout_seconds: float | None = None,
        min_answer_tokens: int = MIN_CHAT_ANSWER_TOKENS,
        stop_repeats: bool = False,
    ) -> None:
        """Initialize the Ollama client.

        ``model``, ``base_url`` and ``timeout_seconds`` come from the model
        configuration; without them the ``RIP_OLLAMA_*`` settings apply.
        ``think`` turns a reasoning model's thinking on or off; ``None``
        leaves the model's default. The timeout is how long Ollama may stay
        silent, not how long an answer may take: answers are streamed, so
        it only fires when no token arrives for that long.
        ``min_answer_tokens`` is the answer room the context window must
        leave after the prompt. ``stop_repeats`` ends an answer that keeps
        repeating a sentence; leave it off where repeated lines are normal,
        such as generated code.
        """

        self._settings = settings

        self._model = model or settings.chat_model

        self._host = base_url or settings.base_url

        # None is left out of the request by the client (exclude_none), so
        # an unset value changes nothing for servers or models without it.
        self._think = think

        self._timeout_seconds = timeout_seconds or settings.timeout_seconds

        self._min_answer_tokens = min_answer_tokens

        self._stop_repeats = stop_repeats

        self._client = Client(
            host=self._host,
            timeout=self._timeout_seconds,
            trust_env=trusts_proxy_settings(self._host),
        )

    def generate(
        self,
        prompt: ChatPrompt,
    ) -> ChatResponse:
        """Generate a chat response using Ollama.

        Streams under the hood, so a long answer on a slow machine is not
        mistaken for a stalled server.
        """

        content = "".join(
            chunk.content
            for chunk in self.stream(
                prompt,
            )
        )

        if not content:
            raise ChatProviderError(
                "Ollama returned a chat response with no content.",
            )

        return ChatResponse(
            content=content,
        )

    def stream(
        self,
        prompt: ChatPrompt,
    ) -> Iterator[ChatChunk]:
        """Stream a chat response using Ollama."""

        messages = self._build_messages(
            prompt,
        )

        # Ollama otherwise uses its default window and cuts a long prompt
        # silently, so say how much room this prompt needs.
        prompt_tokens = (
            count_tokens(
                "".join(
                    message["content"]
                    for message in messages
                ),
            )
            + _TOKENS_PER_MESSAGE * len(messages)
        )

        num_ctx, num_predict = choose_window(
            prompt_tokens,
            self._min_answer_tokens,
        )

        try:
            stream = self._client.chat(
                model=self._model,
                messages=messages,
                stream=True,
                think=self._think,
                options={
                    "num_ctx": num_ctx,
                    "num_predict": num_predict,
                },
            )

            guard = RepetitionGuard() if self._stop_repeats else None

            for response in stream:
                content = response.message.content

                if content and guard is not None:
                    keep = guard.add(
                        content,
                    )

                    if keep is not None:
                        # Closing the stream makes Ollama stop generating.
                        # Do it before yielding, so the model stops even if
                        # the reader goes away at the next chunk. What was
                        # already yielded cannot be taken back.
                        close = getattr(stream, "close", None)

                        if close is not None:
                            close()

                        if keep:
                            yield ChatChunk(
                                content=content[:keep],
                                is_final=False,
                            )

                        yield ChatChunk(
                            content=REPETITION_NOTE,
                            is_final=False,
                        )

                        return

                if content:
                    yield ChatChunk(
                        content=content,
                        is_final=False,
                    )

                # Say so when the cap cut the answer short, rather than
                # leaving a sentence hanging with no explanation.
                if response.done and response.done_reason == "length":
                    yield ChatChunk(
                        content=truncation_note(num_predict),
                        is_final=False,
                    )

        except ResponseError as error:
            raise ChatProviderError(
                str(
                    error,
                ),
            ) from error

        except httpx.TimeoutException as error:
            raise ChatProviderError(
                f"Ollama at {self._host} sent nothing for "
                f"{self._timeout_seconds:g} seconds. The model may still be "
                "loading or the machine may be overloaded; try again.",
            ) from error

        except (ConnectionError, httpx.HTTPError) as error:
            # The client raises the built-in ConnectionError when Ollama is
            # not running; left unhandled it became a bare HTTP 500.
            raise ChatProviderError(
                f"Could not reach Ollama at {self._host}. Is it running?",
            ) from error

    def _build_messages(
        self,
        prompt: ChatPrompt,
    ) -> list[dict[str, str]]:
        """Convert a chat prompt into Ollama messages."""

        return [
            self._build_message(
                message,
            )
            for message in prompt.messages
        ]

    def _build_message(
        self,
        message: ChatMessage,
    ) -> dict[str, str]:
        """Convert a chat message into an Ollama message."""

        return {
            "role": message.role.value,
            "content": message.content,
        }