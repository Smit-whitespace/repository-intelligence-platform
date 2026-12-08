"""Hide secrets in what the model is shown.

The pattern checks (``app.review.values``) look at one line and at its
start, which is right for judging a change. The model is shown code, so
masking here is wider: a quoted value beside a secret-like name anywhere
in a line, and the body of a private key line by line. Stored paths stay
real; only the text sent to the model is masked.

Every pass over a line is linear in its length: quoted strings are found
in one walk, and each is judged by looking at no more than 80 characters
before and after it.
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

_WINDOW = 80
_QUOTES = "'\"`"
_OPERATORS = ("===", "!==", "==", "!=", ":=", "=>", "=", ":")
_COMPARISONS = ("===", "!==", "==", "!=")
_CLOSERS = "])'\"`"
_NAME_CHARS = "_.-"
_AFTER = re.compile(
    r"""\s*(?:===|!==|==|!=)\s*(?P<name>[A-Za-z_][\w.\[\]"'`\-]*)"""
)
_NAME_PARTS = re.compile(r"""[.\[\]"'`]+""")
_BEGIN_KEY = re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")
_END_KEY = re.compile(r"-----END [A-Z ]*PRIVATE KEY-----")
_PEM_HEADER = re.compile(r"(?:Proc-Type|DEK-Info):")
_BASE64 = re.compile(r"[A-Za-z0-9+/=]+")
_LONG_BASE64 = 40
_EDGE = " \t\"'`,+\\"


def mask_path(path: str) -> str:
    """A path with its credential-shaped tokens masked, for the model's eyes."""

    return _mask_tokens(path)


def mask_hunk(path: str, lines: Sequence[DiffLine]) -> tuple[DiffLine, ...]:
    """Mask every line of one hunk of ``path``."""

    whole = _key_body_lines(lines)
    is_code = classify_path(path).is_code
    out = []
    for index, line in enumerate(lines):
        text = mask_value(line.text) if index in whole else _mask_text(line.text, is_code)
        out.append(DiffLine(line.side, line.number, text))
    return tuple(out)


def _mask_text(text: str, is_code: bool) -> str:
    text = _mask_inline_key(text)
    text = _mask_strings(text)
    if not is_code:
        found = assignment_in(text)
        if found is not None and is_secret_like_key(found[0]) and not is_placeholder(found[1]):
            text = text.replace(found[1], mask_value(found[1]))
    return _mask_tokens(text)


def _mask_tokens(text: str) -> str:
    # Longest first, so a token inside a longer one cannot leave a tail behind.
    for token in sorted(set(credential_tokens(text)), key=len, reverse=True):
        text = text.replace(token, mask_value(token))
    return text


# --- quoted strings ----------------------------------------------------------


def _mask_strings(text: str) -> str:
    """Mask the content of each quoted string that a secret-like name owns."""

    spans: list[tuple[int, int]] = []
    for opening, closing in _strings(text):
        if closing - opening <= 1:
            continue
        value = text[opening + 1 : closing]
        if is_placeholder(value):
            continue
        if _name_before(text, opening) or _name_after(text, closing):
            spans.append((opening + 1, closing))
    for start, end in reversed(spans):
        text = text[:start] + mask_value(text[start:end]) + text[end:]
    return text


def _strings(text: str) -> list[tuple[int, int]]:
    """(opening quote, closing quote) of each string; an unclosed one ends at
    the end of the line, where ``closing`` equals ``len(text)``."""

    found = []
    size = len(text)
    i = 0
    while i < size:
        quote = text[i]
        if quote not in _QUOTES:
            i += 1
            continue
        j = i + 1
        while j < size and text[j] != quote:
            j += 2 if text[j] == "\\" else 1
        end = min(j, size)
        found.append((i, end))
        i = end + 1
    return found


def _name_before(text: str, opening: int) -> bool:
    """Is the string a value given to, or compared with, a secret-like name?"""

    floor = max(0, opening - _WINDOW)
    k = opening
    for _ in range(2):  # a prefix such as b, f or rb
        if k > floor and text[k - 1].isalpha():
            k -= 1
    while k > floor and text[k - 1] in " \t":
        k -= 1
    operator = next(
        (op for op in _OPERATORS if k - len(op) >= floor and text.startswith(op, k - len(op))),
        None,
    )
    if operator is None:
        return False
    k -= len(operator)
    while k > floor and text[k - 1] in " \t":
        k -= 1
    while k > floor and text[k - 1] in _CLOSERS:
        k -= 1
    name, k = _name_ending_at(text, k, floor)
    if name and is_secret_like_key(name):
        return True
    if operator == "=" and name:
        # ``password: str = "..."``: the name sits before the annotation.
        while k > floor and text[k - 1] in " \t":
            k -= 1
        if k > floor and text[k - 1] == ":":
            k -= 1
            while k > floor and text[k - 1] in " \t":
                k -= 1
            name, k = _name_ending_at(text, k, floor)
            return bool(name) and is_secret_like_key(name)
    return False


def _name_ending_at(text: str, end: int, floor: int) -> tuple[str, int]:
    k = end
    while k > floor and (text[k - 1].isalnum() or text[k - 1] in _NAME_CHARS):
        k -= 1
    return text[k:end], k


def _name_after(text: str, closing: int) -> bool:
    """Is the string compared with a secret-like name that follows it?"""

    match = _AFTER.match(text, closing + 1, closing + 1 + _WINDOW)
    if match is None:
        return False
    parts = [part for part in _NAME_PARTS.split(match.group("name")) if part]
    return bool(parts) and is_secret_like_key(parts[-1])


# --- private keys ------------------------------------------------------------


def _mask_inline_key(text: str) -> str:
    """A key written on one line, ``"-----BEGIN ...\\nMIIE...\\n-----END ..."``."""

    out = []
    last = 0
    for begin in _BEGIN_KEY.finditer(text):
        if begin.start() < last:
            continue
        end = _END_KEY.search(text, begin.end())
        stop = end.start() if end else len(text)
        body = text[begin.end() : stop]
        squeezed = re.sub(r"\\n|\s", "", body)
        if len(squeezed) >= _LONG_BASE64 and _BASE64.fullmatch(squeezed):
            out.append(text[last : begin.end()])
            out.append(mask_value(body))
            last = stop
    out.append(text[last:])
    return "".join(out)


def _core(text: str) -> str:
    """A line without the quotes, comma, ``+``, ``\\`` and ``\\n`` escape at
    its edges. A space inside stays, so prose is never base64."""

    core = text.strip()
    while True:
        if core.endswith("\\n"):
            stripped = core[:-2]
        else:
            stripped = core.strip(_EDGE)
        if stripped == core:
            return core
        core = stripped


def _is_base64(text: str) -> bool:
    return _BASE64.fullmatch(_core(text)) is not None


def _is_long_base64(text: str) -> bool:
    core = _core(text)
    return len(core) >= _LONG_BASE64 and _BASE64.fullmatch(core) is not None


def _is_key_filler(text: str) -> bool:
    """A header line inside a key, or a blank one."""

    core = _core(text)
    return not core or _PEM_HEADER.match(core) is not None


def _key_body_lines(lines: Sequence[DiffLine]) -> set[int]:
    """Indexes of lines that hold the body of a private key.

    Read once as the code before and once as the code after, because a
    removed key body has no added counterpart. A BEGIN line starts a body
    only if the line after it looks like one, so a scanner that mentions
    the header does not hide the code below it. A hunk may show only the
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
        if _END_KEY.search(text):
            inside = False
            _mask_above_end(texts, n, body)
        elif _BEGIN_KEY.search(text):
            following = texts[n + 1] if n + 1 < len(texts) else None
            inside = following is not None and (
                _is_long_base64(following) or _is_key_filler(following)
            )
        elif inside:
            ahead = texts[n + 1] if n + 1 < len(texts) else ""
            if _is_key_filler(text):
                if text.strip():
                    body.add(n)
            elif _is_long_base64(text):
                body.add(n)
            elif _is_base64(text) and _END_KEY.search(ahead):
                body.add(n)
            else:
                inside = False
    for n in range(len(texts) - 1):
        if _is_long_base64(texts[n]) and _is_long_base64(texts[n + 1]):
            body.update((n, n + 1))
    return body


def _mask_above_end(texts: list[str], end: int, body: set[int]) -> None:
    last = end - 1
    if last >= 0 and _is_base64(texts[last]):
        body.add(last)
        last -= 1
    while last >= 0 and _is_long_base64(texts[last]):
        body.add(last)
        last -= 1
