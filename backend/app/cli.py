"""The ``rip`` command.

Imports only the review code (and the standard library), so running it
never loads the index, models or web server.
"""

import argparse
import io
import sys
from pathlib import Path

from app.review.engine import review_staged
from app.review.git import GitError, hooks_dir, repo_root
from app.review.help_text import EPILOG
from app.review.hook import HOOK_MARKER, install_hook, uninstall_hook
from app.review.report import render_json, render_text

__all__ = ["HOOK_MARKER", "main"]

def _parser() -> argparse.ArgumentParser:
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

    report = review_staged(
        Path.cwd(), block=args.block, accept_reviewed=args.accept_reviewed
    )
    _write(render_json(report) if args.json else render_text(report))
    return report.exit_code


def main(argv: list[str] | None = None) -> int:
    # --help text contains an em dash; a legacy console code page must not crash on it.
    for stream in (sys.stdout, sys.stderr):
        if isinstance(stream, io.TextIOWrapper):
            stream.reconfigure(encoding="utf-8")

    parser = _parser()
    args = parser.parse_args(argv)

    try:
        return _run(args, parser)
    except GitError as error:
        sys.stderr.write(f"rip: {error}\n")
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
