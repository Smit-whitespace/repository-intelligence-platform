"""Which model gives the opinion on a staged change, and where it runs.

Staged code is private. It goes to another machine only if the developer
chose that model for review: a review setting of its own. Without one,
the primary model is used only when it runs on this machine, and
otherwise the review stops with an error. It never moves on to another
model.
"""

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from app.chat.providers import ChatProvider
from app.core.config.models import OllamaSettings
from app.llm.config import (
    ModelConfiguration,
    ProviderType,
    Task,
)
from app.llm.exceptions import ModelConfigurationError
from app.llm.factory import build_chat_provider
from app.llm.locality import hostname_of, is_this_machine
from app.llm.resolver import EffectiveModel, ModelResolver, ModelSource

THIS_MACHINE = "this machine"

OLLAMA_CLOUD = "Ollama's cloud"

ANTHROPIC_HOST = "api.anthropic.com"

UNKNOWN_HOST = "an unknown host"

FIRST_LOOK_ANSWER_TOKENS = 1500
"""Answer room for the first look: a short list of problems."""

SECOND_LOOK_ANSWER_TOKENS = 3000
"""More room for the second look, which thinks before it answers."""


@dataclass(frozen=True)
class ReviewModel:
    """The chosen model, where it runs, and a way to get each look's provider."""

    name: str

    runs_on: str

    first_look: Callable[[], ChatProvider]

    second_look: Callable[[], ChatProvider]


def choose_review_model(
    configuration: ModelConfiguration,
    ollama: OllamaSettings,
    config_path: Path,
) -> ReviewModel:
    """Pick the review model, or refuse when it would send code elsewhere.

    Creating the choice builds no provider and needs no API key; the
    providers are built when a look asks for one.
    """

    effective = ModelResolver(configuration).for_task(
        Task.REVIEW_STAGED,
    )

    runs_on = _runs_on(
        configuration,
        effective,
        ollama,
    )

    if effective.source is ModelSource.PRIMARY and runs_on != THIS_MACHINE:
        raise ModelConfigurationError(
            "Review has no model of its own, and the primary model "
            f"({effective.provider}/{effective.model}) runs on {runs_on}. "
            "Staged code is only sent there if you choose it: set "
            f"capabilities.review in {config_path}.",
        )

    if effective.provider_type is ProviderType.OLLAMA:
        return ReviewModel(
            name=effective.model,
            runs_on=runs_on,
            first_look=lambda: build_chat_provider(
                configuration,
                effective.model_copy(
                    update={
                        "think": False if effective.think is None else effective.think,
                    },
                ),
                ollama,
                min_answer_tokens=FIRST_LOOK_ANSWER_TOKENS,
                stop_repeats=True,
            ),
            second_look=lambda: build_chat_provider(
                configuration,
                effective.model_copy(
                    update={
                        "think": True,
                    },
                ),
                ollama,
                min_answer_tokens=SECOND_LOOK_ANSWER_TOKENS,
                stop_repeats=True,
            ),
        )

    # There is no thinking setting for other providers, so one provider
    # serves both looks. It is built on first use and then kept.
    built: list[ChatProvider] = []

    def shared() -> ChatProvider:
        if not built:
            built.append(
                build_chat_provider(
                    configuration,
                    effective,
                    ollama,
                ),
            )

        return built[0]

    return ReviewModel(
        name=effective.model,
        runs_on=runs_on,
        first_look=shared,
        second_look=shared,
    )


def _runs_on(
    configuration: ModelConfiguration,
    effective: EffectiveModel,
    ollama: OllamaSettings,
) -> str:
    """Say where the model runs: this machine, a host name, or Ollama's cloud."""

    provider = configuration.providers[effective.provider]

    url = provider.base_url

    if not url:
        url = ANTHROPIC_HOST if provider.type is ProviderType.ANTHROPIC else ollama.base_url

    # A local Ollama forwards a cloud model to its cloud, whether it is
    # reached through its own API or through its OpenAI-compatible one.
    if is_this_machine(url) or provider.type is ProviderType.OLLAMA:
        if _is_cloud_tag(effective.model):
            return OLLAMA_CLOUD

    if is_this_machine(url):
        return THIS_MACHINE

    return hostname_of(url) or UNKNOWN_HOST


def _is_cloud_tag(
    model: str,
) -> bool:
    tag = model.rpartition(":")[2].strip().lower()

    return tag == "cloud" or tag.endswith("-cloud")
