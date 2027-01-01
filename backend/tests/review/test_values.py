from pathlib import Path

import pytest

from app.review.paths import ONLY_IN_RIP, classify_path, is_rip_itself, own_rules
from app.review.values import (
    has_credential_shape,
    is_placeholder,
    is_secret_like_key,
    literals_in,
    mask_value,
)


@pytest.mark.parametrize(
    "value",
    [
        "",
        "changeme",
        "dev-secret-change-me",
        "<your-key>",
        "${API_KEY}",
        "xxxxxxxx",
        "test",
        "{{ token }}",
        "My-Dummy-Key",
    ],
)
def test_placeholders(value: str) -> None:
    assert is_placeholder(value)


@pytest.mark.parametrize("value", ["testing-real-9f3k", "s3cr3t-Pa55"])
def test_not_placeholders(value: str) -> None:
    assert not is_placeholder(value)


@pytest.mark.parametrize(
    "value",
    [
        "sk-" + "a" * 48,
        "AKIA" + "B" * 16,
        "ghp_" + "c" * 36,
        "eyJhbGciOi.eyJzdWIiOi.c2lnbmF0dXJl",
        "-----BEGIN RSA PRIVATE KEY-----",
        "xoxb-1234567890-abcdef",
    ],
)
def test_credential_shapes(value: str) -> None:
    assert has_credential_shape(value)


@pytest.mark.parametrize(
    "value",
    ["OLLAMA_BASE_URL", "/api/v1/workspace/search", "qwen3.6", "sk-test"],
)
def test_not_credential_shapes(value: str) -> None:
    assert not has_credential_shape(value)


def test_secret_like_key() -> None:
    assert is_secret_like_key("DB_PASSWORD")
    assert is_secret_like_key("openai-api-key")
    assert not is_secret_like_key("OLLAMA_BASE_URL")


def test_masking() -> None:
    assert mask_value("sk-" + "a" * 48) == "sk-a…(51 chars)"
    assert mask_value("short-pass") == "(10 chars)"


def test_literals_in() -> None:
    assert literals_in("assert t == \"abc\" and x == 'def'") == ["abc", "def"]
    assert literals_in("DB_PASSWORD=s3cr3t") == ["s3cr3t"]
    assert literals_in("# API_KEY=val") == ["val"]
    assert literals_in('KEY="q"') == ["q"]


def test_classify_path() -> None:
    assert classify_path("backend/tests/test_a.py").is_test
    assert classify_path("web/src/a.spec.ts").is_test
    assert classify_path("web/__tests__/a.js").is_test
    assert classify_path("pkg/a_test.py").is_test
    assert not classify_path("app/main.py").is_test
    assert classify_path(".env.example").is_example
    assert classify_path("cfg.dist").is_example
    assert classify_path("app/main.py").is_code
    assert not classify_path("README.md").is_code


def test_rips_own_rules_are_known_by_files_that_only_rip_has() -> None:
    own = [
        "backend/app/review/x.py", "backend/eval/review/x.json", "backend/tests/review/test_x.py"
    ]  # fmt: skip
    listing = "".join(f"100644 1 0\t{path}\0" for path in ONLY_IN_RIP)

    assert own_rules([*own, "backend/app/reviewer/x.py"]) == set(own)
    assert is_rip_itself(listing)
    assert not is_rip_itself("".join(f"100644 1 0\t{path}\0" for path in own))
    assert not is_rip_itself(listing.replace("\t", "\tcopy/"))
    # If one of these moves, RIP's reviews of itself start to report their own examples.
    assert all((Path(__file__).parents[3] / path).is_file() for path in ONLY_IN_RIP)


@pytest.mark.parametrize(
    "value",
    ["/api/task-management-service-status", "risk-assessment-for-the-user-flow"],
)
def test_shape_needs_a_word_boundary(value: str) -> None:
    assert not has_credential_shape(value)


def test_shape_after_punctuation_still_fires() -> None:
    key = "sk-" + "a" * 30
    assert has_credential_shape(f'"{key}"')
    assert has_credential_shape(f"K={key}")
