"""Token counting shared by context assembly and the chat providers."""

import logging
from functools import lru_cache

import tiktoken

logger = logging.getLogger(__name__)

_ENCODING_NAME = "cl100k_base"


@lru_cache(maxsize=1)
def _load_encoding() -> tiktoken.Encoding | None:
    """Load the encoding once; ``None`` means it could not be loaded.

    tiktoken downloads the encoding file on first use, and the machine may be
    offline. The outcome is cached either way, so a failure warns once rather
    than on every count.
    """

    try:
        return tiktoken.get_encoding(_ENCODING_NAME)
    except Exception as error:  # noqa: BLE001 - any load failure means estimate
        logger.warning(
            "Could not load the %s token encoding (%s); estimating token "
            "counts from text length instead.",
            _ENCODING_NAME,
            error,
        )
        return None


def count_tokens(text: str) -> int:
    """Count the tokens in ``text``.

    Special-token text such as ``<|endoftext|>`` is counted as ordinary
    characters: repository files may contain it, and tiktoken would otherwise
    raise. Falls back to about three characters per token when the encoding is
    unavailable.
    """

    encoding = _load_encoding()

    if encoding is None:
        return len(text) // 3 + 1

    return len(
        encoding.encode(
            text,
            disallowed_special=(),
        ),
    )
