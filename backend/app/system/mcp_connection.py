"""Build the commands that connect an MCP client (Claude Code and others) to RIP."""

import json
import shlex

from pydantic import BaseModel


class McpConnection(BaseModel):
    """Copy-ready ways to register RIP's MCP server for one repository."""

    python: str
    backend_directory: str
    root_directory: str
    claude_command: str
    mcp_json: str


def mcp_connection(
    root_directory: str,
    *,
    python: str,
    backend_directory: str,
    windows: bool,
) -> McpConnection:
    """Return the Claude Code command and .mcp.json text for the given repository."""

    def quote(path: str) -> str:
        return f'"{path}"' if windows else shlex.quote(path)

    claude_command = (
        "claude mcp add --transport stdio --scope user "
        f"--env PYTHONPATH={quote(backend_directory)} "
        f"rip -- {quote(python)} -m app.mcp_server --root {quote(root_directory)}"
    )
    mcp_json = json.dumps(
        {
            "mcpServers": {
                "rip": {
                    "type": "stdio",
                    "command": python,
                    "args": ["-m", "app.mcp_server", "--root", root_directory],
                    "env": {"PYTHONPATH": backend_directory},
                }
            }
        },
        indent=2,
    )

    return McpConnection(
        python=python,
        backend_directory=backend_directory,
        root_directory=root_directory,
        claude_command=claude_command,
        mcp_json=mcp_json,
    )
