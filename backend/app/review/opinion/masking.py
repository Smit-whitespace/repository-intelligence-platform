"""Hide secrets in what the model is shown.

The pattern checks (``app.review.values``) look at one line and at its
start, which is right for judging a change. The model is shown code, so
masking here is wider: a secret-like name with a quoted value anywhere
in a line, and the body of a private key line by line. Stored paths stay
real; only the text sent to the model is masked.
"""

import re
from collections.abc import Sequence

from app.review.diff import DiffLine
from app.review.paths import classify_path
from app.review.values import (
    assignment_in,
    credential_tokens,
    is_placeholder,
    is_secret_like_key,
    mask_value,
)

# name, an optional quote and type annotation, = : == != === or !==, then a
# quoted value.
_QUOTED_ENTRY = re.compile(
    r"""(?P<name>[A-Za-z_][\w.\-]*)["']?(?:\s*:\s*[\w\[\]., |]+?)?\s*(?:===?|!==?|[=:])\s*"""
    r"""(?P<quote>["'])(?P<value>(?:\\.|(?!(?P=quote)).)*)(?P=quote)"""
)
# a quoted value, a comparison, then the name: "value" == settings.password
_QUOTED_FIRST = re.compile(
    r"""(?P<quote>["'])(?P<value>(?:\\.|(?!(?P=quote)).)*)(?P=quote)"""
    r"""\s*(?:===?|!==?)\s*(?P<name>[A-Za-z_][\w.\-]*)"""
)
_BEGIN_KEY = re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")
_END_KEY = re.compile(r"-----END [A-Z ]*PRIVATE KEY-----")
_KEY_SPAN = re.compile(
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?(?=-----END [A-Z ]*PRIVATE KEY-----|$)",
    re.DOTALL,
)
_BASE64 = re.compile(r"[A-Za-z0-9+/]+={0,2}")
_LONG_BASE64 = 40
_QUOTE_NOISE = re.compile(r"""\\n|["'\s,+\\]""")


def mask_path(path: str) -> str:
    """A path with its credential-shaped tokens masked, for the model's eyes."""

    return _mask_tokens(path)


def mask_hunk(path: str, lines: Sequence[DiffLine]) -> tuple[DiffLine, ...]:
    """Mask every line of one hunk of ``path``."""

    texts = [line.text for line in lines]
    whole = _key_body_lines(lines)
    is_code = classify_path(path).is_code
    out = []
    for index, line in enumerate(lines):
        text = mask_value(texts[index]) if index in whole else _mask_text(texts[index], is_code)
        out.append(DiffLine(line.side, line.number, text))
    return tuple(out)


def _mask_text(text: str, is_code: bool) -> str:
    text = _KEY_SPAN.sub(lambda match: mask_value(match.group(0)), text)
    text = _QUOTED_ENTRY.sub(_mask_entry, text)
    text = _QUOTED_FIRST.sub(_mask_entry, text)
    if not is_code:
        found = assignment_in(text)
        if found is not None and is_secret_like_key(found[0]) and not is_placeholder(found[1]):
            text = text.replace(found[1], mask_value(found[1]))
    return _mask_tokens(text)


def _mask_entry(match: re.Match[str]) -> str:
    value = match.group("value")
    if not is_secret_like_key(match.group("name")) or is_placeholder(value):
        return match.group(0)
    start = match.start("value") - match.start()
    end = match.end("value") - match.start()
    whole = match.group(0)
    return whole[:start] + mask_value(value) + whole[end:]


def _mask_tokens(text: str) -> str:
    # Longest first, so a token inside a longer one cannot leave a tail behind.
    for token in sorted(set(credential_tokens(text)), key=len, reverse=True):
        text = text.replace(token, mask_value(token))
    return text


def _core(text: str) -> str:
    """A line without the quotes, commas and escapes of a quoted key line."""

    return _QUOTE_NOISE.sub("", text)


def _is_long_base64(text: str) -> bool:
    core = _core(text)
    return len(core) >= _LONG_BASE64 and _BASE64.fullmatch(core) is not None


def _key_body_lines(lines: Sequence[DiffLine]) -> set[int]:
    """Indexes of lines that hold the body of a private key.

    Read once as the code before and once as the code after, because a
    removed key body has no added counterpart. A hunk may show only the
    middle or the end of a key, so an END line masks the base64-looking
    lines above it, and a run of two such lines is masked on its own.
    """

    found: set[int] = set()
    for side in ("added", "removed"):
        indexes = [i for i, line in enumerate(lines) if line.side != side]
        texts = [lines[i].text for i in indexes]
        found.update(indexes[n] for n in _body_in(texts))
    return found


def _body_in(texts: list[str]) -> set[int]:
    body: set[int] = set()
    inside = False
    for n, text in enumerate(texts):
        has_begin = _BEGIN_KEY.search(text) is not None
        has_end = _END_KEY.search(text) is not None
        if has_end:
            inside = False
            last = n - 1
            if last >= 0 and _BASE64.fullmatch(_core(texts[last])) and last not in body:
                body.add(last)
                last -= 1
            while last >= 0 and _is_long_base64(texts[last]):
                body.add(last)
                last -= 1
        elif has_begin:
            inside = True
        elif inside:
            body.add(n)
    for n in range(len(texts) - 1):
        if _is_long_base64(texts[n]) and _is_long_base64(texts[n + 1]):
            body.update((n, n + 1))
    return body
