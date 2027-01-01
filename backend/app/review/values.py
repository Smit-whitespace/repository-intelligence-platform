"""Judge literal values: placeholders, credential shapes, secret-like names."""

import re
from collections.abc import Iterator

_PLACEHOLDER_WORDS = (
    "changeme",
    "change-me",
    "change_me",
    "example",
    "dummy",
    "fake",
    "placeholder",
    "your-",
    "your_",
    "xxx",
    "***",
    "replace",
    "todo",
)
_WRAPPERS = (("<", ">"), ("${", "}"), ("{{", "}}"))
_SECRET_WORDS = (
    "password",
    "passwd",
    "secret",
    "token",
    "api_key",
    "apikey",
    "private_key",
    "access_key",
    "credential",
)
# Each shape as its fixed start and the rest. Never after a letter or a digit.
# The pattern begins with the fixed start, and looks behind only after it,
# because ``re`` then skips quickly over text that does not hold it.
_CREDENTIAL_SHAPES = tuple(
    re.compile(f"{start}(?<![A-Za-z0-9]{start}){rest}")
    for start, rest in (
        ("AKIA", r"[0-9A-Z]{16}"),
        ("gh", r"[po]_[A-Za-z0-9]{20,}"),
        ("github_pat_", r"[A-Za-z0-9_]{20,}"),
        ("sk-", r"[A-Za-z0-9_-]{20,}"),
        ("xox", r"[abprs]-[A-Za-z0-9-]{10,}"),
        ("-----BEGIN ", r"[A-Z ]*PRIVATE KEY-----"),
        # The second choice is no token (see ``_credential_matches``): it takes
        # in a long run without the other two parts, so that the run is read
        # once and not again from every "eyJ" in it.
        ("eyJ", r"(?:[A-Za-z0-9_-]++(\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+)|[A-Za-z0-9_-]{20,})"),
        ("AIza", r"[0-9A-Za-z_-]{35}"),
        ("sk_live_", r"[A-Za-z0-9]{20,}"),
        ("rk_live_", r"[A-Za-z0-9]{20,}"),
        ("glpat-", r"[A-Za-z0-9_-]{20,}"),
    )
)
_QUOTED = re.compile(r"""(["'])((?:\\.|(?!\1).)*)\1""")
_ASSIGNMENT = re.compile(
    r"""^(?:export\s+)?["']?([A-Za-z_][\w.\-]*)["']?\s*([=:])\s*(.*)$""",
)
_COMMENT_MARKERS = re.compile(r"^\s*(?:(?:\#|//|;|--)\s*)+")
_INLINE_COMMENT = re.compile(r"\s(?:\#|//)")
_MASK_FROM = 16


def is_placeholder(value: str) -> bool:
    stripped = value.strip()
    if not stripped or len(set(stripped)) == 1:
        return True
    folded = stripped.casefold()
    if folded == "test":
        return True
    if any(stripped.startswith(a) and stripped.endswith(b) for a, b in _WRAPPERS):
        return True
    return any(word in folded for word in _PLACEHOLDER_WORDS)


def _credential_matches(text: str) -> Iterator[re.Match[str]]:
    for shape in _CREDENTIAL_SHAPES:
        matches = shape.finditer(text)
        # Only a JWT has a group, which is empty where its parts are missing.
        yield from (m for m in matches if m.group(1)) if shape.groups else matches


def has_credential_shape(value: str) -> bool:
    return any(True for _ in _credential_matches(value))


def credential_tokens(text: str) -> list[str]:
    """Every credential-shaped token found anywhere in ``text``."""

    return [m.group(0) for m in _credential_matches(text)]


def credential_spans(text: str) -> list[tuple[int, int]]:
    """Where each credential-shaped token starts and ends in ``text``."""

    return [m.span() for m in _credential_matches(text)]


def is_secret_like_key(name: str) -> bool:
    folded = name.casefold().replace("-", "_")
    return any(word in folded for word in _SECRET_WORDS)


def _unquote(raw: str) -> str:
    raw = raw.strip()
    if raw[:1] in ("'", '"'):
        end = raw.find(raw[0], 1)
        if end != -1:
            return raw[1:end]
    cut = _INLINE_COMMENT.search(raw)
    if cut is not None:
        raw = raw[: cut.start()]
    return raw.strip().rstrip(",;").strip().strip("\"'")


def assignment_in(line: str) -> tuple[str, str] | None:
    """Return ``(name, value)`` for ``NAME=value`` or ``name: value`` lines.

    A line commented out with ``#``, ``//``, ``;`` or ``--`` still counts, but
    only when its value is a single token (and, for ``:``, holds a digit), so
    prose such as ``# password: required`` is not mistaken for a value.
    """

    marker = _COMMENT_MARKERS.match(line)
    body = line[marker.end() :] if marker else line
    match = _ASSIGNMENT.match(body.lstrip())
    if match is None:
        return None
    value = _unquote(match.group(3))
    if marker and (
        len(value.split()) != 1
        or (match.group(2) == ":" and not any(c.isdigit() for c in value))
    ):
        return None
    return match.group(1), value


def literals_in(line: str) -> list[str]:
    found = [match.group(2) for match in _QUOTED.finditer(line)]
    assignment = assignment_in(line)
    if assignment is not None and assignment[1] not in found:
        found.append(assignment[1])
    return found


def mask_value(value: str) -> str:
    count = f"({len(value)} chars)"
    if len(value) < _MASK_FROM:
        return count
    return f"{value[:4]}…{count}"


def secret_values(line: str) -> list[str]:
    """Credential-shaped tokens, and the non-placeholder value of a secret-like name."""

    found = [t for t in credential_tokens(line) if has_credential_shape(t)]
    assignment = assignment_in(line)
    if assignment is not None:
        name, value = assignment
        if is_secret_like_key(name) and not is_placeholder(value):
            found.append(value)
    return found
