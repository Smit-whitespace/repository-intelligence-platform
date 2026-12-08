from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.chat.ollama_provider import OllamaChatProvider
from app.core.config.models import OllamaSettings
from app.llm.config import (
    LOOPBACK_HOSTS,
    Capability,
    ModelConfiguration,
    Task,
)
from app.llm.exceptions import ModelConfigurationError
from app.main import app
from app.review.opinion.model_choice import choose_review_model

CONFIG_PATH = Path("/home/dev/.rip/models.json")

LOCAL = "http://localhost:11434"


def _configuration(
    primary: dict[str, Any] | None = None,
    providers: dict[str, Any] | None = None,
    **levels: Any,
) -> ModelConfiguration:
    return ModelConfiguration.model_validate(
        {
            "providers": providers
            or {
                "ollama": {"type": "ollama"},
                "claude": {
                    "type": "anthropic",
                    "api_key_env": "RIP_TEST_ANTHROPIC_API_KEY",
                },
                "far": {"type": "ollama", "base_url": "http://gpu-box:11434"},
            },
            "primary": primary or {"provider": "ollama", "model": "qwen3:8b"},
            "embedding": {"provider": "ollama", "model": "nomic-embed-text"},
            **levels,
        },
    )


def _choose(configuration: ModelConfiguration):
    return choose_review_model(configuration, OllamaSettings(), CONFIG_PATH)


def test_the_loopback_hosts_are_public() -> None:
    assert "localhost" in LOOPBACK_HOSTS


def test_review_has_its_own_capability_and_task() -> None:
    assert Capability.REVIEW.value == "review"
    assert Task.REVIEW_STAGED.value == "review.staged"


def test_unconfigured_review_uses_a_local_primary() -> None:
    model = _choose(_configuration())

    assert model.name == "qwen3:8b"
    assert model.runs_on == "this machine"


def test_creating_the_choice_builds_no_provider_and_needs_no_key(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("RIP_TEST_ANTHROPIC_API_KEY", raising=False)

    model = _choose(
        _configuration(
            capabilities={
                "review": {"provider": "claude", "model": "claude-opus-5-5"},
            },
        ),
    )

    assert model.runs_on == "api.anthropic.com"

    with pytest.raises(ModelConfigurationError, match="RIP_TEST_ANTHROPIC_API_KEY"):
        model.first_look()


HOSTED = {"provider": "claude", "model": "claude-opus-5-5"}
REMOTE = {"provider": "far", "model": "qwen3:8b"}
CLOUD = {"provider": "ollama", "model": "gpt-oss:120b-cloud"}


@pytest.mark.parametrize(
    ("primary", "message"),
    [
        (
            HOSTED,
            "the primary model (claude/claude-opus-5-5) runs on api.anthropic.com.",
        ),
        (REMOTE, "the primary model (far/qwen3:8b) runs on gpu-box."),
        (
            CLOUD,
            "the primary model (ollama/gpt-oss:120b-cloud) runs on Ollama's cloud.",
        ),
    ],
)
def test_a_primary_that_is_not_this_machine_is_refused(
    primary: dict[str, Any],
    message: str,
) -> None:
    with pytest.raises(ModelConfigurationError) as raised:
        _choose(_configuration(primary=primary))

    assert str(raised.value) == (
        "Review has no model of its own, and "
        + message
        + " Staged code is only sent there if you choose it: "
        + f"set capabilities.review in {CONFIG_PATH}."
    )


@pytest.mark.parametrize("primary", [HOSTED, REMOTE, CLOUD])
@pytest.mark.parametrize("where", ["capability", "task"])
def test_a_chosen_review_model_is_used_wherever_it_runs(
    primary: dict[str, Any],
    where: str,
) -> None:
    levels = (
        {"capabilities": {"review": primary}}
        if where == "capability"
        else {"tasks": {"review.staged": primary}}
    )

    model = _choose(_configuration(primary=primary, **levels))

    assert model.name == primary["model"]


@pytest.mark.parametrize(
    ("url", "runs_on"),
    [
        ("http://localhost:11434", "this machine"),
        ("http://LOCALHOST:11434", "this machine"),
        ("localhost:11434", "this machine"),
        ("http://127.0.0.1:11434", "this machine"),
        ("http://[::1]:11434", "this machine"),
        ("http://localhost.evil.com:11434", "localhost.evil.com"),
        ("http://127.0.0.1@evil.com:11434", "evil.com"),
        ("http://evil.com/localhost", "evil.com"),
        ("http://localhost.:11434", "localhost."),
        ("http://user:pw@localhost:11434", "this machine"),
        ("http://", "an unknown host"),
    ],
)
def test_only_the_real_host_counts_as_this_machine(
    url: str,
    runs_on: str,
) -> None:
    configuration = _configuration(
        providers={"ollama": {"type": "ollama", "base_url": url}},
        capabilities={"review": {"provider": "ollama", "model": "qwen3:8b"}},
    )

    assert _choose(configuration).runs_on == runs_on


def test_the_default_ollama_address_comes_from_the_settings() -> None:
    configuration = _configuration(
        capabilities={"review": {"provider": "ollama", "model": "qwen3:8b"}},
    )

    model = choose_review_model(
        configuration,
        OllamaSettings(base_url="http://other-host:11434"),
        CONFIG_PATH,
    )

    assert model.runs_on == "other-host"


@pytest.mark.parametrize("model_name", ["cloud", "qwen3-coder:480b-cloud"])
def test_cloud_models_run_in_ollamas_cloud_whatever_the_host(
    model_name: str,
) -> None:
    configuration = _configuration(
        capabilities={"review": {"provider": "ollama", "model": model_name}},
    )

    assert _choose(configuration).runs_on == "Ollama's cloud"


def test_a_model_that_only_mentions_cloud_is_not_a_cloud_model() -> None:
    configuration = _configuration(
        capabilities={"review": {"provider": "ollama", "model": "cloudy:8b"}},
    )

    assert _choose(configuration).runs_on == "this machine"


def test_the_task_setting_beats_the_capability_setting() -> None:
    configuration = _configuration(
        capabilities={"review": {"provider": "ollama", "model": "a:1b"}},
        tasks={"review.staged": {"provider": "ollama", "model": "b:2b"}},
    )

    assert _choose(configuration).name == "b:2b"


def test_ollama_looks_with_the_configured_thinking_then_with_thinking() -> None:
    first = _choose(_configuration()).first_look()
    second = _choose(_configuration()).second_look()

    assert isinstance(first, OllamaChatProvider)
    assert isinstance(second, OllamaChatProvider)
    assert first._think is False  # noqa: SLF001
    assert first._stop_repeats is True  # noqa: SLF001
    assert first._min_answer_tokens == 1500  # noqa: SLF001
    assert second._think is True  # noqa: SLF001
    assert second._min_answer_tokens == 3000  # noqa: SLF001


def test_the_first_look_uses_the_think_setting_when_there_is_one() -> None:
    configuration = _configuration(
        capabilities={
            "review": {"provider": "ollama", "model": "qwen3:8b", "think": True},
        },
    )

    first = _choose(configuration).first_look()

    assert first._think is True  # noqa: SLF001


def test_other_providers_use_the_same_provider_for_both_looks(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("RIP_TEST_ANTHROPIC_API_KEY", "test-key")

    model = _choose(
        _configuration(capabilities={"review": HOSTED}),
    )

    assert model.first_look() is model.second_look()


def test_the_effective_models_list_review_and_its_task(
    model_config_path: Path,
) -> None:
    response = TestClient(app).get("/api/v1/models/effective")

    operations = [model["operation"] for model in response.json()["models"]]

    assert "review" in operations
    assert "review.staged" in operations


def test_an_old_configuration_file_without_review_still_loads() -> None:
    configuration = ModelConfiguration.model_validate(
        {
            "version": 1,
            "providers": {"ollama": {"type": "ollama"}},
            "primary": {"provider": "ollama", "model": "qwen3:8b"},
            "capabilities": {"chat": {"provider": "ollama", "model": "a:1b"}},
            "embedding": {"provider": "ollama", "model": "nomic-embed-text"},
        },
    )

    assert Capability.REVIEW not in configuration.capabilities
    assert _choose(configuration).name == "qwen3:8b"


@pytest.mark.parametrize(
    "model_name",
    ["GPT-OSS:120B-CLOUD", "x:Cloud", "x:CLOUD", "x:120b-Cloud", "x: cloud "],
)
def test_the_cloud_tag_is_found_in_any_letter_case(
    model_name: str,
) -> None:
    configuration = _configuration(
        capabilities={"review": {"provider": "ollama", "model": model_name}},
    )

    assert _choose(configuration).runs_on == "Ollama's cloud"


def test_a_cloud_model_behind_ollamas_openai_endpoint_is_not_local() -> None:
    configuration = _configuration(
        providers={
            "ollama": {"type": "ollama"},
            "compat": {
                "type": "openai_compatible",
                "base_url": "http://localhost:11434/v1",
            },
        },
        primary={"provider": "compat", "model": "gpt-oss:120b-cloud"},
    )

    with pytest.raises(ModelConfigurationError, match="Ollama's cloud"):
        _choose(configuration)


def test_an_unconfigured_primary_is_refused_when_the_default_address_is_remote() -> None:
    with pytest.raises(ModelConfigurationError, match="runs on other-host"):
        choose_review_model(
            _configuration(),
            OllamaSettings(base_url="http://other-host:11434"),
            CONFIG_PATH,
        )
