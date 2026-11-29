"""The ``rip`` command.

Imports only the review code (and the standard library), so running it
never loads the index, models or web server.

The review code is imported inside ``main``: an import failure in a broken
install is then caught like any other error and reported as exit code 2,
which the pre-commit hook treats as "RIP did not run" and lets the commit
through. Exit code 1 always means a real finding blocks.
"""

import argparse
import io
import os
import sys
from pathlib import Path

__all__ = ["ACCEPT_REVIEWED_ENV", "main"]

ACCEPT_REVIEWED_ENV = "RIP_ACCEPT_REVIEWED"
"""Set to ``1`` to act as ``--accept-reviewed`` (the human override for hooks)."""


def _parser() -> argparse.ArgumentParser:
    from app.review.help_text import EPILOG

    parser = argparse.ArgumentParser(
        prog="rip", description="Repository Intelligence Platform"
    )
    commands = parser.add_subparsers(dest="command", required=True)

    review = commands.add_parser(
        "review",
        help="check staged git changes for AI-specific problems",
        description="Check staged git changes for AI-specific problems.",
        epilog=EPILOG,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    review.add_argument(
        "--staged", action="store_true", help="check the staged changes"
    )
    review.add_argument(
        "--block",
        action="store_true",
        help="exit 1 on any open finding, not just secret files",
    )
    review.add_argument(
        "--accept-reviewed",
        action="store_true",
        help="with --block, do not block on findings accepted by a note in the commit",
    )
    review.add_argument("--json", action="store_true", help="print the report as JSON")
    review.add_argument(
        "--install-hook",
        action="store_true",
        help="install a git pre-commit hook (use --block if you commit from a GUI client)",
    )
    review.add_argument(
        "--uninstall-hook", action="store_true", help="remove the hook RIP installed"
    )
    return parser


def _write(text: str) -> None:
    sys.stdout.flush()
    sys.stdout.buffer.write(text.encode("utf-8"))
    sys.stdout.buffer.flush()


def _run(args: argparse.Namespace, parser: argparse.ArgumentParser) -> int:
    from app.review.engine import review_staged
    from app.review.git import hooks_dir, repo_root
    from app.review.hook import install_hook, uninstall_hook
    from app.review.report import render_json, render_text

    if args.install_hook:
        repo = repo_root(Path.cwd())
        target = install_hook(repo, block=args.block, python=Path(sys.executable))
        mode = "blocks commits on findings" if args.block else "only warns"
        _write(f"Installed the pre-commit hook at {target} ({mode}).\n")
        if not args.block:
            _write(
                "GUI git clients hide output from a hook that succeeds, so a warning "
                "can go unseen there. If you commit from one, reinstall with "
                "`rip review --install-hook --block`.\n"
            )
        return 0

    if args.uninstall_hook:
        repo = repo_root(Path.cwd())
        if uninstall_hook(repo):
            _write(f"Removed the pre-commit hook from {hooks_dir(repo)}.\n")
        else:
            _write("No hook installed by RIP was found; nothing was removed.\n")
        return 0

    if not args.staged:
        parser.error("choose --staged, --install-hook or --uninstall-hook")

    accept_reviewed = (
        args.accept_reviewed or os.environ.get(ACCEPT_REVIEWED_ENV) == "1"
    )
    report = review_staged(Path.cwd(), block=args.block, accept_reviewed=accept_reviewed)
    _write(render_json(report) if args.json else render_text(report))
    return report.exit_code


def main(argv: list[str] | None = None) -> int:
    # --help text contains an em dash; a legacy console code page must not crash on it.
    for stream in (sys.stdout, sys.stderr):
        if isinstance(stream, io.TextIOWrapper):
            stream.reconfigure(encoding="utf-8")

    try:
        parser = _parser()
        args = parser.parse_args(argv)
        return _run(args, parser)
    except Exception as error:  # a broken install or a bug must not look like a finding
        _error(error)
        return 2


def _error(error: Exception) -> None:
    """One line on stderr. Only a ``GitError``'s own message is shown: it is
    written for the reader and holds paths, never file content. Any other
    exception is named by type only, since its text could quote content."""

    message = _git_error_message(error) or (
        f"the review did not run ({type(error).__name__}). "
        "Reinstall RIP, or report the problem if it persists."
    )
    sys.stderr.write(f"rip: {message}\n")
    sys.stderr.flush()


def _git_error_message(error: Exception) -> str | None:
    try:
        from app.review.git import GitError
        from app.review.report import printable
    except Exception:  # the review package itself cannot be imported
        return None
    return printable(str(error)) if isinstance(error, GitError) else None


if __name__ == "__main__":
    raise SystemExit(main())
