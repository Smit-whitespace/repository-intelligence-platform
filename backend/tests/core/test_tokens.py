"""Tests for token counting."""

import pytest
import tiktoken

from app.chat.ollama_provider import choose_window
from app.core import tokens
from app.core.tokens import count_tokens


@pytest.fixture(autouse=True)
def _fresh_encoding_cache():
    tokens._load_encoding.cache_clear()  # noqa: SLF001
    yield
    tokens._load_encoding.cache_clear()  # noqa: SLF001


def test_special_token_text_counts_as_ordinary_text() -> None:
    assert count_tokens("a <|endoftext|> b") > 3


def test_estimates_when_the_encoding_cannot_load(monkeypatch) -> None:
    def fail(name: str):
        raise OSError("offline")

    monkeypatch.setattr(tiktoken, "get_encoding", fail)

    assert count_tokens("x" * 300) == 101


@pytest.mark.parametrize(
    ("prompt", "least", "expected"),
    [
        (1_000, 2_048, (8_192, 4_096)),
        (4_700, 2_048, (8_192, 3_022)),  # estimate 5,170
        (5_600, 2_048, (16_384, 4_096)),  # 6,160 + 2,048 > 8,192
        (30_000, 4_096, (65_536, 4_096)),
        (200_000, 4_096, (131_072, 4_096)),
    ],
)
def test_choose_window(prompt, least, expected) -> None:
    assert choose_window(prompt, least) == expected
