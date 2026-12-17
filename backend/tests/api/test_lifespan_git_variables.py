"""The long-running API forgets git's repository variables when it starts."""

import os

import pytest
from fastapi.testclient import TestClient

from app.main import create_application


def test_the_api_lifespan_clears_the_repository_variables(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("GIT_DIR", "/elsewhere/.git")
    monkeypatch.setenv("GIT_INDEX_FILE", "/elsewhere/index")

    with TestClient(create_application()):
        assert "GIT_DIR" not in os.environ
        assert "GIT_INDEX_FILE" not in os.environ
