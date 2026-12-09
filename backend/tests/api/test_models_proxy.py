"""The client that lists Ollama's models follows the proxy rule of the other clients."""

from types import SimpleNamespace
from typing import Any

import pytest

from app.api.routes import models as model_routes


@pytest.mark.parametrize(
    ("base_url", "trusts_proxy"),
    [
        ("http://localhost:11434", False),
        ("http://127.0.0.1:11434", False),
        ("http://gpu.example.com:11434", True),
    ],
)
def test_the_model_list_client_never_sends_local_requests_through_a_proxy(
    monkeypatch: pytest.MonkeyPatch, base_url: str, trusts_proxy: bool
) -> None:
    made: dict[str, Any] = {}

    def fake_client(**kwargs: Any) -> object:
        made.update(kwargs)
        return object()

    monkeypatch.setattr(model_routes, "Client", fake_client)
    monkeypatch.setattr(
        model_routes,
        "runtime_settings",
        SimpleNamespace(settings=SimpleNamespace(ollama=SimpleNamespace(base_url=base_url))),
    )

    model_routes._ollama_client()

    assert made["host"] == base_url
    assert made["trust_env"] is trusts_proxy
