from pathlib import Path

import pytest

from app.core.security.secret_files import is_example_name, is_secret_like_name
from app.workspace.service import _is_secret_like

_NAMES = [
    ".env", ".envrc", ".netrc", "_netrc", ".npmrc", ".pypirc",
    ".git-credentials", ".pgpass", "credentials", "credentials.json",
    "a.pem", "a.key", "a.p12", "a.pfx", "a.jks", "a.keystore", "A.PEM",
    "id_rsa", "id_dsa", "id_ecdsa", "id_ed25519", "id_rsa.pub",
    ".env.local", ".env.example", ".env.sample", ".env.template",
    ".env.dist", "app.py", "README.md", "environment.py", "credentials.txt",
]


@pytest.mark.parametrize("name", _NAMES)
def test_secret_rules_unchanged(name: str) -> None:
    assert is_secret_like_name(name) == _is_secret_like(Path("d") / name)


def test_known_verdicts() -> None:
    assert is_secret_like_name(".env")
    assert is_secret_like_name("id_rsa")
    assert not is_secret_like_name("id_rsa.pub")
    assert not is_secret_like_name(".env.example")


@pytest.mark.parametrize(
    "name", [".env.example", ".env.sample", ".env.template", ".env.dist"]
)
def test_example_names(name: str) -> None:
    assert is_example_name(name)
    assert not is_example_name(".env")
