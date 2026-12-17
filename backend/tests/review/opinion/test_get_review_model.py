from pathlib import Path
from unittest.mock import MagicMock

import pytest

from app.dependencies import providers
from app.llm.config import ModelConfiguration
from app.review.opinion.model_choice import ReviewModel


def test_the_review_model_is_chosen_from_the_current_configuration_every_time(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    configurations = [MagicMock(spec=ModelConfiguration), MagicMock(spec=ModelConfiguration)]
    loads = iter(configurations)
    seen: list[tuple[ModelConfiguration, Path]] = []

    class _Store:
        path = tmp_path / "models.json"

        def load(self) -> ModelConfiguration:
            return next(loads)

    def choose(configuration: ModelConfiguration, ollama: object, path: Path) -> ReviewModel:
        seen.append((configuration, path))
        return ReviewModel(
            name="m", runs_on="this machine", first_look=lambda: None, second_look=lambda: None  # type: ignore[arg-type,return-value]
        )

    monkeypatch.setattr(providers, "get_model_config_store", lambda: _Store())
    monkeypatch.setattr(providers, "choose_review_model", choose)

    first = providers.get_review_model()
    second = providers.get_review_model()

    assert first is not second  # not cached: a changed configuration applies at once
    assert [item[0] for item in seen] == configurations
    assert seen[0][1] == tmp_path / "models.json"
