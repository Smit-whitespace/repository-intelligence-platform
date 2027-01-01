"""Install and remove RIP's optional git pre-commit hook.

The hook is a POSIX ``sh`` script, which is what git runs on every
platform (Git for Windows bundles its own ``sh``). It calls RIP's
interpreter by the absolute path written in at install time, so it works
from git's shell and from GUI clients that have no ``PATH`` set up.

The interpreter runs in isolated mode (``-I -c``). Git runs hooks from the
work-tree root, and without ``-I`` Python would put that directory first
on ``sys.path``: a repository with its own top-level ``app`` package would
then shadow RIP, either failing to import or running the repository's
code in place of RIP. ``-I`` also ignores ``PYTHONPATH``. The ``-c``
launcher imports ``app.cli`` itself and exits 3 if that fails, so a
half-removed install is not mistaken for a finding (exit 1).

It fails open: if the interpreter is gone, or RIP exits with anything
other than 0 (nothing blocks) or 1 (something blocks), the hook says
loudly that RIP did not run or could not finish every check, and lets the
commit through. A broken tool must not stop every commit. A staged secret
file still blocks: RIP exits 1 for it even when another check fails.
"""

import stat
from pathlib import Path

from app.review.git import GitError, hooks_dir

HOOK_MARKER = "# installed by rip review"

_HOOK_NAME = "pre-commit"


def _quote(path: Path) -> str:
    text = path.as_posix()
    for special in ("\\", '"', "$", "`"):
        text = text.replace(special, "\\" + special)
    return f'"{text}"'


_LAUNCHER = """\
import sys
try:
    from app.cli import main
except ImportError:
    sys.exit(3)
sys.exit(main(sys.argv[1:]))"""
"""Run as ``python -I -c``: exit 3 if RIP's package cannot be imported (a
half-removed install), otherwise RIP's own exit code. It holds no single
quote, so it can sit inside ``'...'`` in ``sh`` unchanged, and no other
quote, so nothing needs escaping on the way to a Windows command line."""


def hook_command(*, block: bool, python: Path) -> str:
    """The shell command that runs RIP's review, as written into the hook."""

    command = f"{_quote(python)} -I -c '{_LAUNCHER}' review --staged"
    return command + " --block" if block else command


def hook_script(*, block: bool, python: Path) -> str:
    """Return the text of the pre-commit hook."""

    reinstall = (
        'echo "Reinstall the hook with: rip review --install-hook'
        f'{" --block" if block else ""}" >&2\n'
    )
    return (
        "#!/bin/sh\n"
        f"{HOOK_MARKER}\n"
        f"if [ -f {_quote(python)} ]; then\n"
        f"    {hook_command(block=block, python=python)}\n"
        "    status=$?\n"
        '    if [ "$status" -eq 0 ] || [ "$status" -eq 1 ]; then\n'
        '        exit "$status"\n'
        "    fi\n"
        '    if [ "$status" -eq 3 ]; then\n'
        '        echo "RIP\'s check did not run: its Python package could not be '
        'imported (exit status 3); reinstall RIP first." >&2\n'
        "    else\n"
        '        echo "RIP could not finish every check (exit status $status)." >&2\n'
        "    fi\n"
        f"    {reinstall}"
        '    echo "The commit is allowed to continue." >&2\n'
        "    exit 0\n"
        "fi\n"
        'echo "RIP\'s check did not run: its Python interpreter was not found." >&2\n'
        f"{reinstall}"
        'echo "The commit is allowed to continue." >&2\n'
        "exit 0\n"
    )


def install_hook(repo: Path, *, block: bool, python: Path) -> Path:
    """Write RIP's pre-commit hook where git looks for hooks.

    Replaces a hook RIP installed earlier. Raises ``GitError`` rather than
    overwrite a hook RIP did not install.
    """

    target = hooks_dir(repo) / _HOOK_NAME

    if target.exists() and HOOK_MARKER not in target.read_text(
        encoding="utf-8", errors="replace"
    ):
        raise GitError(
            f"{target} already exists and was not installed by RIP, so it was "
            "left unchanged.\n"
            "To use RIP from it, add this line to that hook:\n"
            f"    {hook_command(block=block, python=python)}"
        )

    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(
        hook_script(block=block, python=python), encoding="utf-8", newline="\n"
    )
    target.chmod(target.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)

    return target


def uninstall_hook(repo: Path) -> bool:
    """Remove RIP's pre-commit hook. Returns whether one was removed."""

    target = hooks_dir(repo) / _HOOK_NAME

    if not target.is_file():
        return False
    if HOOK_MARKER not in target.read_text(encoding="utf-8", errors="replace"):
        return False

    target.unlink()
    return True
