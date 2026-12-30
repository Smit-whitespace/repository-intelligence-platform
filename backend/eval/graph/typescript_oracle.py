"""Ask the TypeScript compiler who uses which definition.

The work is done by ``typescript_oracle.cjs``, which Node runs. It reads the
files with every tsconfig.json of the project, and those that none of them
names with TypeScript's usual settings.
"""

import json
import shutil
import subprocess
from collections.abc import Collection
from pathlib import Path

from eval.graph.compare import Answer, ToolMissing

_SCRIPT = Path(__file__).with_name("typescript_oracle.cjs")
_SECONDS = 600


def typescript_answer(root: Path, files: Collection[str], node_modules: Path) -> Answer:
    """Every use in ``files`` of what those files define."""

    node = shutil.which("node")

    if node is None:
        raise ToolMissing("node is not installed")

    if not (node_modules / "typescript" / "package.json").is_file():
        raise ToolMissing(f"there is no typescript in {node_modules}")

    asked = {"root": str(root), "nodeModules": str(node_modules), "files": sorted(files)}

    try:
        done = subprocess.run(
            [node, str(_SCRIPT)],
            input=json.dumps(asked),
            capture_output=True,
            encoding="utf-8",
            timeout=_SECONDS,
        )
    except subprocess.TimeoutExpired:
        raise ToolMissing(f"TypeScript did not end in {_SECONDS} seconds") from None

    if done.returncode:
        # Not its message, which may quote code.
        raise ToolMissing(f"node ended with {done.returncode}")

    found = json.loads(done.stdout)

    return Answer(
        # Of ``type X`` beside ``class X`` the one that says more comes last.
        places={
            ((target, name), path, line): kind
            for target, name, kind, path, line in sorted(
                found["uses"], key=lambda use: use[2] != "value"
            )
        },
        # Interface members are no definitions, so their places say it.
        interface_methods=frozenset(),
        files=frozenset(found["files"]),
        unknown=frozenset((path, line, name) for path, line, name in found["unknown"]),
        classes=frozenset((path, name) for path, name in found["classes"]),
    )
