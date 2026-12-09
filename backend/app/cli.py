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
from typing import TYPE_CHECKING, cast

if TYPE_CHECKING:
    from collections.abc import Generator

    from app.review.opinion.model_choice import ReviewModel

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
        "--ask-model",
        action="store_true",
        help="with --staged, also ask the configured model for its opinion (can be wrong)",
    )
    review.add_argument(
        "--all",
        action="store_true",
        help="with --ask-model, also show problems the second look rejected",
    )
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


def _stderr_is_terminal() -> bool:
    return sys.stderr.isatty()


def _progress(text: str) -> None:
    sys.stderr.write(text + "\n")
    sys.stderr.flush()


def _review_model() -> "ReviewModel":
    """The model that gives the opinion, from the user's model configuration.

    Imported here so that a review without ``--ask-model`` never loads the
    model code (ADR-0023).
    """

    from app.core.config.provider import get_settings
    from app.llm.store import (
        ModelConfigStore,
        configuration_from_ollama_settings,
        default_config_path,
    )
    from app.review.opinion.model_choice import choose_review_model

    settings = get_settings()
    path = (
        Path(settings.models.config_path).expanduser()
        if settings.models.config_path
        else default_config_path()
    )
    store = ModelConfigStore(
        path=path, defaults=configuration_from_ollama_settings(settings.ollama)
    )
    return choose_review_model(store.load(), settings.ollama, path)


def _ask_model(repo: Path, *, show_all: bool) -> tuple[dict[str, object] | None, str | None, str]:
    """Ask the model about the staged changes.

    Returns the opinion as data, the error to show (or ``None``), and the
    opinion as text. Raises ``KeyboardInterrupt`` after closing the review.
    """

    from app.chat.exceptions import ChatProviderError
    from app.llm.exceptions import ModelConfigurationError
    from app.review.opinion import reviewer
    from app.review.opinion.models import Opinion, Progress
    from app.review.opinion.render import opinion_data, render_opinion

    steps = {"reading": "Reading part", "checking": "Checking problem"}
    show_progress = _stderr_is_terminal()
    try:
        model = _review_model()
        # It is a generator; closing it stops the review where it is.
        stream = cast(
            "Generator[Progress | Opinion]", reviewer.review_staged_opinion(repo, model)
        )
        try:
            for item in stream:
                if isinstance(item, Progress):
                    if show_progress:
                        _progress(f"{steps[item.step]} {item.number} of {item.total}…")
                elif isinstance(item, Opinion):
                    return opinion_data(item), None, render_opinion(item, show_all=show_all)
        finally:
            stream.close()
        raise RuntimeError("the review gave no opinion")
    except (ChatProviderError, ModelConfigurationError) as error:
        return None, str(error), ""
    except Exception as error:  # its text could quote code, so only the type is shown
        return None, f"the model review did not work ({type(error).__name__}).", ""


def _run(args: argparse.Namespace, parser: argparse.ArgumentParser) -> int:
    from app.review.engine import review_staged
    from app.review.git import hooks_dir, repo_root
    from app.review.hook import install_hook, uninstall_hook
    from app.review.report import render_json, render_text

    if args.all and not args.ask_model:
        parser.error("--all only works with --ask-model")
    if args.ask_model and (args.install_hook or args.uninstall_hook):
        parser.error("--ask-model cannot be combined with --install-hook or --uninstall-hook")
    if args.ask_model and not args.staged:
        parser.error("--ask-model needs --staged")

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
    if not args.ask_model:
        _write(render_json(report) if args.json else render_text(report))
        return report.exit_code

    from app.review.report import safe_text, terminal_text

    if not args.json:
        _write(render_text(report))  # the pattern report comes first, before the model is asked
    try:
        opinion, error, text = _ask_model(Path.cwd(), show_all=args.all)
    except KeyboardInterrupt:
        sys.stderr.write("Stopped.\n")
        return 130
    if args.json:
        extra: dict[str, object] = {
            "opinion": opinion,
            "opinion_error": safe_text(error) if error is not None else None,
        }
        _write(render_json(report, extra) + "\n")
    elif error is not None:
        sys.stderr.write(f"rip: {terminal_text(error)}\n")
    else:
        _write("\n" + text)
    if report.exit_code:
        return report.exit_code
    return 2 if error is not None else 0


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
