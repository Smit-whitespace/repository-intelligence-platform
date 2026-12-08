"""A model server on this machine is never reached through a proxy."""

from collections.abc import Callable

import httpx
import pytest

from app.chat.ollama_provider import OllamaChatProvider
from app.core.config.models import OllamaSettings
from app.indexing.ollama_provider import OllamaEmbeddingProvider
from app.llm.locality import hostname_of, is_this_machine
from app.llm.providers.openai_compatible import (
    OpenAICompatibleChatProvider,
    OpenAICompatibleEmbeddingProvider,
)


@pytest.mark.parametrize(
    ("url", "host", "local"),
    [
        ("http://localhost:11434", "localhost", True),
        ("LOCALHOST:11434", "localhost", True),
        ("http://127.0.0.1:11434/v1", "127.0.0.1", True),
        ("http://[::1]:11434", "::1", True),
        ("http://localhost.:11434", "localhost.", False),
        ("http://user:pw@localhost:11434", "localhost", True),
        ("http://localhost.evil.com", "localhost.evil.com", False),
        ("http://127.0.0.1@evil.com", "evil.com", False),
        ("", "", False),
    ],
)
def test_the_host_is_parsed_not_searched_for(
    url: str,
    host: str,
    local: bool,
) -> None:
    assert hostname_of(url) == host
    assert is_this_machine(url) is local


def _proxy_routes(
    client: httpx.Client,
) -> int:
    # With proxy settings trusted, httpx adds a route for them.
    return len(client._mounts)  # noqa: SLF001


def _ollama_chat(url: str) -> httpx.Client:
    return OllamaChatProvider(OllamaSettings(), base_url=url)._client._client  # noqa: SLF001


def _ollama_embedding(url: str) -> httpx.Client:
    return OllamaEmbeddingProvider(OllamaSettings(), base_url=url)._client._client  # noqa: SLF001


def _openai_chat(url: str) -> httpx.Client:
    return OpenAICompatibleChatProvider(url, "m", None)._client  # noqa: SLF001


def _openai_embedding(url: str) -> httpx.Client:
    return OpenAICompatibleEmbeddingProvider(url, "m", None)._client  # noqa: SLF001


CLIENTS: list[Callable[[str], httpx.Client]] = [
    _ollama_chat,
    _ollama_embedding,
    _openai_chat,
    _openai_embedding,
]


@pytest.fixture(autouse=True)
def _proxy(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HTTP_PROXY", "http://proxy.invalid:3128")
    monkeypatch.setenv("HTTPS_PROXY", "http://proxy.invalid:3128")


@pytest.mark.parametrize("build", CLIENTS)
@pytest.mark.parametrize(
    "url",
    ["http://localhost:11434/v1", "http://127.0.0.1:1234/v1", "http://[::1]:11434"],
)
def test_a_client_of_this_machine_ignores_proxy_settings(
    build: Callable[[str], httpx.Client],
    url: str,
) -> None:
    assert _proxy_routes(build(url)) == 0


@pytest.mark.parametrize("build", CLIENTS)
def test_a_client_of_another_host_keeps_the_proxy_settings(
    build: Callable[[str], httpx.Client],
) -> None:
    assert _proxy_routes(build("http://gpu-box:11434/v1")) > 0
