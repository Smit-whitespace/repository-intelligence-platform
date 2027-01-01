"""The ``rip`` command.

Imports only the review code (and the standard library), so running it
never loads the index, models or web server.

The review code is imported inside ``main``: an import failure in a broken
install is then caught like any other error and reported as exit code 2,
which the pre-commit hook treats as "RIP did not finish" and lets the commit
through. Exit code 1 always means a real finding blocks, and it is kept when
the report cannot be shown.
"""

import argparse
import gc
import io
import os
import sys
from pathlib import Path
from typing import TYPE_CHECKING, cast

if TYPE_CHECKING:
    from collections.abc import Generator

    from app.review.opinion.model_choice import ReviewModel
    from app.review.report import ReviewReport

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
        "--impact",
        nargs="?",
        const=True,
        choices=["all"],
        help="with --staged, also list the places the change may have broken; =all lists everything",
    )
    review.add_argument(
        "--ask-model",
        action="store_true",
        help="with --staged, also ask the configured model for its opinion (can be wrong)",
    )
    review.add_argument(
        "--all",
        action="store_true",
        help="show the model's possible problems, hidden by default, each with its second look's verdict",
    )
    review.add_argument(
        "--install-hook",
        action="store_true",
        help="install a git pre-commit hook (use --block if you commit from a GUI client)",
    )
    review.add_argument(
        "--uninstall-hook", action="store_true", help="remove the hook RIP installed"
    )

    _add_boundaries(commands)
    return parser


def _add_boundaries(commands: "argparse._SubParsersAction[argparse.ArgumentParser]") -> None:
    from app.review.help_text import BOUNDARIES_EPILOG

    boundaries = commands.add_parser(
        "boundaries",
        help="check every tracked file against the import rules in rip-rules.toml",
        description="Check every tracked file against the import rules in rip-rules.toml.",
        epilog=BOUNDARIES_EPILOG,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    boundaries.add_argument(
        "--init",
        action="store_true",
        help="write a rip-rules.toml with one example, switched off",
    )


def _write(text: str) -> None:
    sys.stdout.flush()
    sys.stdout.buffer.write(text.encode("utf-8", errors="replace"))
    sys.stdout.buffer.flush()


def _stderr_is_terminal() -> bool:
    return sys.stderr.isatty()


def _progress(text: str) -> None:
    sys.stderr.write(text + "\n")
    sys.stderr.flush()


def _review_model() -> "ReviewModel":
    """The model that gives the opinion, from the user's model configuration.

    The one place that chooses it is ``get_review_model``; it is imported here so
    that a review without ``--ask-model`` never loads the model code (ADR-0023).
    """

    from app.dependencies.providers import get_review_model

    return get_review_model()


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
        # The change is read first and the model is chosen only if there is
        # something to ask it, so a broken configuration cannot hide "nothing
        # to review". It is a generator; closing it stops the review where it is.
        stream = cast(
            "Generator[Progress | Opinion]",
            reviewer.review_staged_with(repo, _review_model),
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

    if args.all and not args.ask_model:
        parser.error("--all only works with --ask-model")
    if args.ask_model and (args.install_hook or args.uninstall_hook):
        parser.error("--ask-model cannot be combined with --install-hook or --uninstall-hook")
    if args.ask_model and not args.staged:
        parser.error("--ask-model needs --staged")

    if args.impact and (args.install_hook or args.uninstall_hook):
        parser.error("--impact cannot be combined with --install-hook or --uninstall-hook")
    if args.impact and not args.staged:
        parser.error("--impact needs --staged")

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
    try:
        return _show(args, report)
    except Exception as error:
        if report.exit_code != 1:
            raise
        _say_what_blocks(report, error)
        return 1


def _boundaries(args: argparse.Namespace) -> int:
    from app.review.import_rules import (
        RULES_FILE,
        check_everything,
        create_rules_file,
        render_boundaries,
    )

    if args.init:
        if not create_rules_file(Path.cwd()):
            _write(f"{RULES_FILE} already exists; nothing was changed.\n")
            return 2
        _write(
            f"Created {RULES_FILE} with one example, switched off. "
            'Write a rule of your own in it, then run "rip boundaries".\n'
        )
        return 0

    report = check_everything(Path.cwd())
    _write(render_boundaries(report))
    return report.exit_code


def _say_what_blocks(report: "ReviewReport", error: Exception) -> None:
    """The report could not be shown, but the commit is blocked all the same:
    name the staged secret files on stderr, if that still works."""

    try:
        from app.review.report import terminal_text

        lines = [f"rip: the report could not be shown ({type(error).__name__})."]
        lines += [
            f"RIP-S3  {terminal_text(item.finding.path)}"
            for item in report.findings
            if item.finding.check_id == "RIP-S3"
        ]
        lines.append("The commit is blocked.")
        sys.stderr.write("\n".join(lines) + "\n")
        sys.stderr.flush()
    except Exception:  # nothing more can be said; the exit code still blocks
        pass
    _drop_broken_streams()


def _drop_broken_streams() -> None:
    """Replace a standard stream that cannot be written to.

    Python flushes both when it ends, and exits with 120 instead of our code if
    that fails; the hook would then let the commit through.
    """

    try:
        sys.stdout.flush()
    except Exception:
        sys.stdout = io.StringIO()
    try:
        sys.stderr.flush()
    except Exception:
        sys.stderr = io.StringIO()


def _find_impact(
    report: "ReviewReport", *, show_all: bool
) -> tuple[dict[str, object] | None, str | None, str]:
    """What the staged change may have broken, in the form of ``_ask_model``.

    The code for it is loaded only here, and never with a secret file staged: a
    parser that ends the process must not let such a commit through.
    """

    from app.review.report import SKIPPED_FOR_SECRET

    if any(item.finding.always_blocks for item in report.findings):
        reason = f"not run: {SKIPPED_FOR_SECRET}"
        return None, reason, f"Impact: {reason}.\n"
    try:
        from app.review.impact import impact_data, render_impact, staged_impact

        # The files read stay in memory to the end, so looking for garbage among
        # them is a tenth of the time for nothing.
        gc.disable()
        impact = staged_impact(Path.cwd())
        return impact_data(impact), None, render_impact(impact, show_all=show_all)
    except Exception as error:  # its text could quote code, so only the type is shown
        return None, f"the impact list did not work ({type(error).__name__})", ""
    finally:
        gc.enable()


def _show_impact(report: "ReviewReport", *, show_all: bool) -> None:
    """Print the list below the report. Nothing here changes the exit code."""

    try:
        _, error, text = _find_impact(report, show_all=show_all)
        if text:
            _write("\n" + text)
        else:
            sys.stderr.write(f"rip: {error}\n")
            sys.stderr.flush()
    except Exception:  # the output cannot be written to any more
        _drop_broken_streams()


def _show(args: argparse.Namespace, report: "ReviewReport") -> int:
    """Print the report, and what else was asked for; returns the exit code."""

    from app.review.report import render_json, render_text, safe_text, terminal_text

    extra: dict[str, object] = {}
    show_all = args.impact == "all"
    if not args.json:
        _write(render_text(report))  # the pattern report comes first, before all that takes time
    try:
        if args.impact and args.json:
            extra["impact"], extra["impact_error"], _ = _find_impact(report, show_all=show_all)
        elif args.impact:
            _show_impact(report, show_all=show_all)
    except KeyboardInterrupt:
        sys.stderr.write("Stopped.\n")
        return 130

    if not args.ask_model:
        if args.json:
            _write(render_json(report, extra))
        return report.exit_code

    try:
        opinion, error, text = _ask_model(Path.cwd(), show_all=args.all)
    except KeyboardInterrupt:
        sys.stderr.write("Stopped.\n")
        return 130
    if args.json:
        extra["opinion"] = opinion
        extra["opinion_error"] = safe_text(error) if error is not None else None
        _write(render_json(report, extra))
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
        return _boundaries(args) if args.command == "boundaries" else _run(args, parser)
    except Exception as error:  # a broken install or a bug must not look like a finding
        _error(error)
        return 2


def _error(error: Exception) -> None:
    """One line on stderr. Only a ``GitError``'s own message is shown: it is
    written for the reader and holds paths, never file content. Any other
    exception is named by type only, since its text could quote content."""

    message = _git_error_message(error) or (
        f"the check did not run ({type(error).__name__}). "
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
