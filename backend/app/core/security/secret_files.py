"""The rule for files that conventionally hold credentials.

Workspace tools and the staged-change review both decide here whether a
file may be read, so the two can never disagree. The rule looks only at
a file's name, never at its content.
"""

from pathlib import PurePosixPath

_SECRET_FILE_NAMES = frozenset(
    {
        ".env",
        ".envrc",
        ".netrc",
        "_netrc",
        ".npmrc",
        ".pypirc",
        ".git-credentials",
        ".pgpass",
        "credentials",
        "credentials.json",
    },
)

_SECRET_SUFFIXES = frozenset(
    {
        ".pem",
        ".key",
        ".p12",
        ".pfx",
        ".jks",
        ".keystore",
    },
)

_SSH_PRIVATE_KEY_PREFIXES = (
    "id_rsa",
    "id_dsa",
    "id_ecdsa",
    "id_ed25519",
)

_SAFE_TEMPLATE_SUFFIXES = (
    ".example",
    ".sample",
    ".template",
    ".dist",
)


def is_example_name(
    name: str,
) -> bool:
    """Return whether a file name is a template such as ``.env.example``."""

    return name.casefold().endswith(_SAFE_TEMPLATE_SUFFIXES)


def is_secret_like_name(
    name: str,
) -> bool:
    """Return whether a file name suggests the file holds credentials.

    Templates such as ``.env.example`` are not secret-like, and neither
    are SSH public keys (``id_rsa.pub``).
    """

    folded = name.casefold()

    if is_example_name(folded):
        return False

    if (
        folded in _SECRET_FILE_NAMES
        or PurePosixPath(folded).suffix in _SECRET_SUFFIXES
    ):
        return True

    if folded.startswith(_SSH_PRIVATE_KEY_PREFIXES) and not folded.endswith(".pub"):
        return True

    return folded.startswith(".env.")
