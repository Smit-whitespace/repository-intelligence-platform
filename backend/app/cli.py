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
from app.review.hook import HOOK_MARKER, install_hook, uninstall_hook
from app.review.report import render_json, render_text

__all__ = ["HOOK_MARKER", "main"]

_EPILOG = """\
Accepting a finding on purpose:
  Put a note on the same line or the line above, in the code file's own
  comment style, with a reason of at least three words:

      rip: accepted RIP-XN — reason

  For example, in Python:   # rip: accepted RIP-E1 — upstream types are wrong, see issue 1234
  in JavaScript:            // rip: accepted RIP-T1 — flaky on CI, tracked in issue 77
  RIP-XN is the check ID shown in the output. Accepted findings are listed
  separately; with --block they still block unless --accept-reviewed is given.

These checks catch common forms only. A staged secret file (.env, keys) is
never read, and always blocks the commit.

Exit codes: 0 nothing blocks, 1 something blocks, 2 an error.
"""


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="rip", description="Repository Intelligence Platform"
    )
    commands = parser.add_subparsers(dest="command", required=True)

    review = commands.add_parser(
        "review",
        help="check staged git changes for AI-specific problems",
        description="Check staged git changes for AI-specific problems.",
        epilog=_EPILOG,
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
