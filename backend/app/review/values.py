"""Judge literal values: placeholders, credential shapes, secret-like names."""

import re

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
_CREDENTIAL_SHAPES = tuple(
    re.compile(pattern)
    for pattern in (
        r"AKIA[0-9A-Z]{16}",
        r"gh[po]_[A-Za-z0-9]{20,}",
        r"github_pat_[A-Za-z0-9_]{20,}",
        r"sk-[A-Za-z0-9_-]{20,}",
        r"xox[abprs]-[A-Za-z0-9-]{10,}",
        r"-----BEGIN [A-Z ]*PRIVATE KEY-----",
        r"eyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+",
    )
)
_QUOTED = re.compile(r"""(["'])((?:\\.|(?!\1).)*)\1""")
_ASSIGNMENT = re.compile(
    r"""^\s*(?:\#\s*)?(?:export\s+)?["']?([A-Za-z_][\w.\-]*)["']?\s*[=:]\s*(.*)$""",
)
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


def has_credential_shape(value: str) -> bool:
    return any(shape.search(value) for shape in _CREDENTIAL_SHAPES)


def is_secret_like_key(name: str) -> bool:
    folded = name.casefold().replace("-", "_")
    return any(word in folded for word in _SECRET_WORDS)


def _unquote(raw: str) -> str:
    raw = raw.strip().rstrip(",;").strip()
    if len(raw) >= 2 and raw[0] == raw[-1] and raw[0] in "\"'":
        return raw[1:-1]
    return raw


def assignment_in(line: str) -> tuple[str, str] | None:
    """Return ``(name, value)`` for ``NAME=value`` or ``name: value`` lines,
    including ones commented out with ``#``."""

    match = _ASSIGNMENT.match(line)
    if match is None:
        return None
    return match.group(1), _unquote(match.group(2))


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
