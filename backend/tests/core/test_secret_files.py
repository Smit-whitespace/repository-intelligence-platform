from pathlib import Path

import pytest

from app.core.security.secret_files import is_example_name, is_secret_like_name
from app.workspace.service import _is_secret_like

_SECRET = [
    ".env", ".envrc", ".netrc", "_netrc", ".npmrc", ".pypirc",
    ".git-credentials", ".pgpass", "credentials", "credentials.json",
    "a.pem", "a.key", "a.p12", "a.pfx", "a.jks", "a.keystore", "A.PEM",
    "id_rsa", "id_dsa", "id_ecdsa", "id_ed25519", ".env.local",
]
_NOT_SECRET = [
    ".env.example", ".env.sample", ".env.template", ".env.dist",
    "id_rsa.pub", "app.py", "README.md", "environment.py", "credentials.txt",
]


@pytest.mark.parametrize("name", _SECRET)
def test_secret_names_are_secret(name: str) -> None:
    assert is_secret_like_name(name)
    assert _is_secret_like(Path("d") / name)


@pytest.mark.parametrize("name", _NOT_SECRET)
def test_other_names_are_not_secret(name: str) -> None:
    assert not is_secret_like_name(name)
    assert not _is_secret_like(Path("d") / name)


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
