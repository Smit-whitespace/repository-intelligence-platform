"""Hide secrets in what the model is shown.

The pattern checks (``app.review.values``) look at one line and at its
start, which is right for judging a change. The model is shown code, so
masking here is wider: a quoted value beside a secret-like name anywhere
in a line, and the body of a private key line by line. Stored paths stay
real; only the text sent to the model is masked.

Every pass over a line is linear in its length: quoted strings are found
in one walk, each is judged by looking at no more than 80 characters
before and after it, and a line is rebuilt once from its pieces however
many spans are masked in it.
"""

import re
from collections.abc import Sequence
from pathlib import PurePosixPath

from app.review.diff import DiffLine
from app.review.paths import classify_path
from app.review.values import (
    assignment_in,
    credential_spans,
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
_BEARER = re.compile(r"""\b(?:Bearer|Basic)[ \t]+(?P<token>[^\s'"`]{16,})""", re.IGNORECASE)
_NAME_ONLY = re.compile(r"[\w.\-]+")
_MAX_NAME = 80
# A compose list item, or a keyword such as ``ENV``, before ``NAME=value``.
# The name is capped, so a long line is never searched for a long name.
_LIST_OR_KEYWORD = re.compile(r"\s*(?:-\s+)*(?:(?i:export|env|arg|set)\s+)?")
_ENV_ASSIGNMENT = re.compile(
    r"""\s*(?:-\s+)*(?:(?i:export|env|arg|set)\s+)?["']?(?P<name>[A-Z][A-Z0-9_]{0,79})=(?P<value>[^\s'"`]+)["']?\s*"""
)
_DOCKER_ENV = re.compile(
    r"""\s*(?i:env|arg)\s+(?P<name>[\w.\-]{1,80})(?:\s*=\s*|[ \t]+)(?P<value>\S.*)"""
)
# ``Name: value`` or ``Name=value`` making up a whole string, such as the
# header in ``curl -H "X-Api-Key: ..."``.
_HEADER = re.compile(r"""\s*(?P<name>[A-Za-z][\w.\-]{0,79})\s*[:=]\s*(?P<value>\S.*)""")
_HEADER_SCHEME = re.compile(r"(?:Bearer|Basic)[ \t]+", re.IGNORECASE)
_AUTH_NAMES = ("authorization",)
# What a log line puts in place of a value: ``{token}``, ``${TOKEN}``, ``%s``.
_REFERENCE = re.compile(r"""(?:\{[^{}]*\}|\$\{?[\w.]+\}?|%\(?\w*\)?[sd])[\s'"`,;)]*""")
# ``scheme://user:password@host``. At most 700 characters after ``://`` are
# looked at, so a line made of ``://`` is never rescanned.
_URL_PASSWORD = re.compile(r"""://[^\s/:@'"`]{0,200}:(?P<password>[^\s/'"`]{1,500})@""")
# A line that gives a secret-like name its value on the lines after it.
_OPENER = re.compile(
    r"""(?P<indent>\s*)(?:-\s+)*(?:(?i:export|env|arg|set|const|let|var|final|static)\s+)*"""
    r"""["']?(?P<name>[A-Za-z_][\w.\-]{0,79})["']?\s*(?::\s*[\w\[\], .|]{1,60})?"""
    r"""(?P<op>=|:)(?:\s*(?P<open>\(|\[|\\|[|>][+\-]?\d*))?\s*(?:(?:\#|//).*)?"""
)
_MAX_OPENER_LINE = 300
# A line that is itself an entry, ``name: ...``, ``name = ...`` or ``NAME=...``,
# so it is not the wrapped value of the line above it.
_ENTRY = re.compile(
    r"""\s*(?:-\s+)*(?:"[\w.\-]{1,80}"|'[\w.\-]{1,80}'|[A-Za-z_][\w.\-]{0,79})"""
    r"""\s*(?:=(?!=)\s*\S|:(?:\s|$))"""
)
# Under a YAML ``:`` only ``name:`` is an entry: ``=`` there is part of a value
# such as a connection string or base64 padding.
_YAML_ENTRY = re.compile(
    r"""\s*(?:"[\w.\-]{1,80}"|'[\w.\-]{1,80}'|[A-Za-z_][\w.\-]{0,79})\s*:(?:\s|$)"""
)
_TRAILING = " \t)],;\\"
_BLOCK_MARK = re.compile(r"[|>][+\-]?\d*")
# Languages whose unquoted expressions are code, not values. The pattern
# checks keep their own, shorter list (``app.review.paths``).
_MASKING_CODE_SUFFIXES = frozenset(
    {
        ".go", ".java", ".cs", ".rs", ".rb", ".php", ".kt", ".kts", ".swift",
        ".c", ".h", ".cpp", ".cc", ".cxx", ".hpp", ".hh",
    }
)


def mask_path(path: str) -> str:
    """A path with its credential-shaped tokens masked, for the model's eyes."""

    return _mask_tokens(path)


def mask_hunk(path: str, lines: Sequence[DiffLine]) -> tuple[DiffLine, ...]:
    """Mask every line of one hunk of ``path``."""

    whole = _key_body_lines(lines)
    carried = _carried_lines(lines)
    is_code = classify_path(path).is_code or PurePosixPath(path).suffix.lower() in _MASKING_CODE_SUFFIXES
    out = []
    for index, line in enumerate(lines):
        if index in whole:
            text = mask_value(line.text)
        else:
            text = line.text
            if index in carried:
                text = _mask_carried(text, carried[index])
            text = _mask_text(text, is_code)
        out.append(DiffLine(line.side, line.number, text))
    return tuple(out)


def _mask_text(text: str, is_code: bool) -> str:
    text = _mask_inline_key(text)
    text = _mask_url_passwords(text)
    text = _mask_strings(text)
    text = _mask_assigned(text, is_code)
    return _mask_tokens(text)


def _mask_tokens(text: str) -> str:
    # Overlapping tokens are masked as one span, so a token inside a longer
    # one cannot leave a tail behind.
    return _splice(text, credential_spans(text))


def _splice(text: str, spans: list[tuple[int, int]]) -> str:
    """``text`` with each span masked, built once from its pieces.

    Overlapping spans count as one. Splitting and joining once keeps this
    linear however many spans there are; cutting the line at each span would
    copy the whole line each time.
    """

    if not spans:
        return text
    pieces: list[str] = []
    last = 0
    start, end = None, None
    for begin, stop in sorted(spans):
        if start is not None and end is not None and begin <= end:
            end = max(end, stop)
            continue
        if start is not None and end is not None:
            pieces.append(text[last:start])
            pieces.append(mask_value(text[start:end]))
            last = end
        start, end = begin, stop
    if start is not None and end is not None:
        pieces.append(text[last:start])
        pieces.append(mask_value(text[start:end]))
        last = end
    pieces.append(text[last:])
    return "".join(pieces)


# --- values given to a name outside quotes ---------------------------------------


def _mask_assigned(text: str, is_code: bool) -> str:
    """Mask ``NAME=value`` forms where a secret-like name is given an unquoted
    value: a compose list item, a Dockerfile ``ENV``, a shell or settings line.

    In code, only an upper-case ``NAME=value`` with no spaces counts, because
    ``password = read_password(reader)`` is an expression, not a value.
    """

    docker = _DOCKER_ENV.fullmatch(text)
    if docker is not None:
        return _mask_group(text, docker, "name", "value")
    env = _ENV_ASSIGNMENT.fullmatch(text)
    if env is not None:
        return _mask_group(text, env, "name", "value")
    if is_code:
        return text
    prefix = _LIST_OR_KEYWORD.match(text)
    skipped = prefix.end() if prefix else 0
    found = assignment_in(text[skipped:])
    if (
        found is not None
        and is_secret_like_key(found[0])
        and not is_placeholder(found[1])
        and not _BLOCK_MARK.fullmatch(found[1])  # ``password: |``: the value is below
    ):
        return text.replace(found[1], mask_value(found[1]))
    return text


def _mask_group(text: str, match: re.Match[str], name: str, value: str) -> str:
    if not is_secret_like_key(match.group(name)):
        return text
    start, end = _trimmed(text, match.start(value), match.end(value))
    if start >= end or is_placeholder(text[start:end]):
        return text
    return _splice(text, [(start, end)])


def _trimmed(text: str, start: int, end: int) -> tuple[int, int]:
    """The span without spaces, quotes and a trailing comma or semicolon."""

    while start < end and text[start] in " \t'\"`":
        start += 1
    while end > start and text[end - 1] in " \t'\"`,;":
        end -= 1
    return start, end


def _mask_url_passwords(text: str) -> str:
    spans = []
    for match in _URL_PASSWORD.finditer(text):
        password = match.group("password")
        if not is_placeholder(password):
            spans.append((match.start("password"), match.end("password")))
    return _splice(text, spans)


# --- values on the lines after a name -------------------------------------------


def _carried_lines(lines: Sequence[DiffLine]) -> dict[int, str]:
    """Lines that hold the value of a secret-like name written on an earlier line.

    The kind is ``bracket`` (``NAME = (`` or ``[``, up to the closing one),
    ``backslash`` (a shell line continued with ``\\``), ``block`` (the more
    indented lines of a YAML ``|`` or ``>`` scalar) or ``next`` (the one
    non-blank line after a bare ``NAME =``, or after a bare ``NAME:`` when
    that line is more indented, as a wrapped assignment or a YAML value is
    written). Read once as the code before and once as the code after, like
    the key bodies.
    """

    found: dict[int, str] = {}
    for side in ("added", "removed"):
        state: tuple[str, int] | None = None
        for index, line in enumerate(lines):
            if line.side == side:
                continue
            text = line.text
            if state is not None:
                kind, column = state
                if kind == "next":
                    if not text.strip():
                        continue
                    state = None
                    if _indent(text) > column and not _is_entry(text, column):
                        found[index] = kind
                        # A carried line may itself open a value of its own.
                        state = _opens_value(text)
                        continue
                elif kind == "block":
                    if not text.strip():
                        continue
                    if _indent(text) > column:
                        found[index] = kind
                        continue
                    state = None
                elif kind == "bracket":
                    found[index] = kind
                    if ")" in text or "]" in text:
                        state = None
                    continue
                else:
                    found[index] = kind
                    if not text.rstrip().endswith("\\"):
                        state = None
                    continue
            state = _opens_value(text)
    return found


def _opens_value(text: str) -> tuple[str, int] | None:
    stripped = text.rstrip()
    if len(stripped) > _MAX_OPENER_LINE:
        return None
    match = _OPENER.fullmatch(stripped)
    if match is None or not is_secret_like_key(match.group("name")):
        return None
    opener = match.group("open")
    if opener is None:
        # Nothing after the operator: the value may be wrapped onto the next
        # line. ``NAME=`` with no space is an empty value (.env, Dockerfile),
        # never a wrapped one. A ``=`` value may sit at any indent; a YAML
        # one must be more indented.
        if match.group("op") == "=":
            return ("next", -1) if stripped[match.start("op") - 1].isspace() else None
        return "next", match.start("name")
    if match.group("op") == "=" and opener in ("(", "[", "\\"):
        return ("backslash" if opener == "\\" else "bracket"), 0
    if match.group("op") == ":" and opener[0] in "|>":
        return "block", match.start("name")
    return None


def _is_entry(text: str, column: int) -> bool:
    """Is the line an entry or list item rather than a wrapped value?

    After ``NAME =`` (``column`` is -1) a ``key: value``, ``key = value`` or
    ``KEY=value`` line is one. After a YAML ``NAME:`` only ``key:`` and a
    ``- `` list item are, so a value with ``=`` in it is still the value.
    """

    if column < 0:
        return _ENTRY.match(text, 0, _MAX_OPENER_LINE) is not None
    return (
        _YAML_ENTRY.match(text, 0, _MAX_OPENER_LINE) is not None
        or text.lstrip().startswith("- ")
    )


def _indent(text: str) -> int:
    return len(text) - len(text.lstrip())


def _mask_carried(text: str, kind: str) -> str:
    """Mask the value on a line that continues a secret-like name's value."""

    if kind == "block":
        start, end = len(text) - len(text.lstrip()), len(text.rstrip())
        return _mask_span(text, start, end)
    strings = _strings(text)
    if strings:
        spans = [
            (opening + 1, closing)
            for opening, closing in strings
            if closing - opening > 1 and not is_placeholder(text[opening + 1 : closing])
        ]
        return _splice(text, spans)
    start = len(text) - len(text.lstrip())
    end = len(text.rstrip(_TRAILING))
    return _mask_span(text, start, end)


def _mask_span(text: str, start: int, end: int) -> str:
    if start >= end or is_placeholder(text[start:end]):
        return text
    return _splice(text, [(start, end)])


# --- quoted strings ----------------------------------------------------------


def _mask_strings(text: str) -> str:
    """Mask the content of each quoted string that a secret-like name owns."""

    spans: list[tuple[int, int]] = []
    strings = _strings(text)
    for index, (opening, closing) in enumerate(strings):
        if closing - opening <= 1:
            continue
        value = text[opening + 1 : closing]
        owned = (
            _name_before(text, opening)
            or _name_after(text, closing)
            or _named_by_previous(text, strings, index)
        )
        if owned and not is_placeholder(value):
            spans.append((opening + 1, closing))
            continue
        header = _header_value(value)
        if header is not None:
            spans.append((opening + 1 + header[0], opening + 1 + header[1]))
        for bearer in _BEARER.finditer(value):  # every token: a pasted header pair has two
            if not is_placeholder(bearer.group("token")):
                spans.append((opening + 1 + bearer.start("token"), opening + 1 + bearer.end("token")))
    return _splice(text, spans)


def _header_value(value: str) -> tuple[int, int] | None:
    """Where the value is in a string that is a whole ``Name: value`` or
    ``Name=value``, if the name is secret-like or is ``Authorization``."""

    match = _HEADER.fullmatch(value)
    if match is None:
        return None
    name = match.group("name")
    if not (is_secret_like_key(name) or name.casefold().endswith(_AUTH_NAMES)):
        return None
    start, end = match.start("value"), match.end("value")
    scheme = _HEADER_SCHEME.match(value, start)
    if scheme is not None:
        start = scheme.end()
    end = len(value.rstrip())
    if start >= end:
        return None
    token = value[start:end]
    if is_placeholder(token) or _REFERENCE.fullmatch(token):
        return None
    return start, end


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
    while k > floor and text[k - 1] in " \t(":  # ``password = ("...")``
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


def _named_by_previous(
    text: str, strings: list[tuple[int, int]], index: int
) -> bool:
    """Is the string the one after a secret-like name, as in
    ``os.Setenv("API_KEY", "...")``? Only a comma and spaces may lie between."""

    if index == 0:
        return False
    before_open, before_close = strings[index - 1]
    opening = strings[index][0]
    if before_close >= len(text) or not 0 < before_close - before_open - 1 <= _MAX_NAME:
        return False
    gap = text[before_close + 1 : opening]
    if "," not in gap or gap.strip(" \t,") or gap.count(",") > 1:
        return False
    name = text[before_open + 1 : before_close]
    return _NAME_ONLY.fullmatch(name) is not None and is_secret_like_key(name)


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
