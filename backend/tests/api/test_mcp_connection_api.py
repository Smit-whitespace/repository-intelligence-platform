"""GET /api/v1/system/mcp-connection builds the commands that connect an MCP client."""

import json
import sys

from fastapi.testclient import TestClient

from app.main import create_application
from app.system.mcp_connection import mcp_connection

URL = "/api/v1/system/mcp-connection"


def test_windows_command_quotes_paths() -> None:
    result = mcp_connection(
        "D:\\My Repo",
        python="C:\\RIP\\.venv\\Scripts\\python.exe",
        backend_directory="C:\\RIP\\backend",
        windows=True,
    )

    assert result.claude_command == (
        'claude mcp add --transport stdio --scope user --env PYTHONPATH="C:\\RIP\\backend" '
        'rip -- "C:\\RIP\\.venv\\Scripts\\python.exe" -m app.mcp_server --root "D:\\My Repo"'
    )


def test_posix_command_uses_shell_quoting() -> None:
    spaced = mcp_connection(
        "/home/u/my repo", python="/rip/python", backend_directory="/rip/backend", windows=False
    )
    plain = mcp_connection(
        "/home/u/repo", python="/rip/python", backend_directory="/rip/backend", windows=False
    )

    assert spaced.claude_command.endswith("--root '/home/u/my repo'")
    assert plain.claude_command.endswith("--root /home/u/repo")


def test_mcp_json_round_trips() -> None:
    root = "/home/u/my repo"

    result = mcp_connection(
        root, python="/rip/python", backend_directory="/rip/backend", windows=False
    )

    server = json.loads(result.mcp_json)["mcpServers"]["rip"]
    assert server["args"] == ["-m", "app.mcp_server", "--root", root]
    assert server["command"] == "/rip/python"
    assert server["env"] == {"PYTHONPATH": "/rip/backend"}


def test_endpoint_rejects_relative_root() -> None:
    response = TestClient(create_application()).get(URL, params={"root_directory": "repo"})

    assert response.status_code == 400


def test_endpoint_returns_running_python(tmp_path) -> None:
    response = TestClient(create_application()).get(URL, params={"root_directory": str(tmp_path)})

    assert response.status_code == 200
    body = response.json()
    assert body["python"] == sys.executable
    assert body["root_directory"] == str(tmp_path)
