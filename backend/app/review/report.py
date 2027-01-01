"""The review result and its two renderings, text and JSON.

Nothing here prints the acceptance syntax, and secret-looking values are
masked even inside a note's reason. The text rendering also escapes control
and format characters, so a staged path holding a newline, an ANSI escape or
a bidi override cannot add, move or erase rows in a terminal.
"""

import json
import re
import unicodedata
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from app.review.models import Finding
from app.review.values import credential_tokens, mask_value

if TYPE_CHECKING:
    from app.graph.resolver import NotFollowed

_SYNTAX = re.compile(r"rip\s*:\s*accepted", re.IGNORECASE)
_REDACTED = "[acceptance syntax removed]"
_NOT_FOLLOWED_SHOWN = 10

SKIPPED_FOR_SECRET = "a staged secret file already blocks this commit"
"""Why a check that loads a parser is skipped when a secret file is staged."""


@dataclass(frozen=True)
class ReviewedFinding:
    finding: Finding
    accepted: bool
    self_accepted: bool
    reason: str | None
    blocks: bool


@dataclass(frozen=True)
class NotRun:
    """A check that could not finish."""

    check: str
    reason: str
    """The exception's type name or a fixed sentence, never the exception's
    message: that could quote the staged code."""


@dataclass(frozen=True)
class ReviewReport:
    findings: tuple[ReviewedFinding, ...]
    checked_files: int
    changed_lines: int
    not_checked: dict[str, int]
    notes: int
    seconds: float
    blocking_requested: bool = False
    generated: tuple[str, ...] = ()
    """Generated or minified code files, skipped by the code checks, by path."""
    long_lines: tuple[tuple[str, int], ...] = ()
    """Added lines over 1,000 characters that the code checks skipped, as
    (path, staged line number). Listed by location only: the content could
    hold anything, a secret included, so it is never printed."""
    not_read: dict[str, int] = field(default_factory=dict)
    """The part of ``not_checked`` that no check reads, not even the one for
    keys: binary files, submodules, files that a partial clone lacks and RIP's own
    check rules."""
    keys_only_tests: int = 0
    """How many files checked for keys only, whole or for one long line, are
    test files. There RIP-S1 looks, and only at quoted or assigned values."""
    import_rules_and_keys: tuple[str, ...] = ()
    """What the import rules and the key check looked at, and no other check: a
    file, or ``path:line`` for a line in ``long_lines``."""
    import_rules_only: tuple[str, ...] = ()
    """Files that only the import rules looked at."""
    not_run: tuple[NotRun, ...] = ()
    """The checks that could not finish, so "0 findings" is never a pass."""
    not_followed: "tuple[NotFollowed, ...]" = ()
    """Imports the import rules could not follow, and files they could not read."""
    names_not_compared: "tuple[NotFollowed, ...]" = ()
    """Files that could not be read when looking for uses of removed names."""
    examples_not_read: "tuple[NotFollowed, ...]" = ()
    """Example files whose values the staged tests were not compared with."""
    not_in_clone: tuple[str, ...] = ()
    """Changed files that a partial clone lacks, secret ones too. In ``not_read``
    the others are counted."""

    @property
    def long_lines_skipped(self) -> int:
        return len(self.long_lines)

    @property
    def exit_code(self) -> int:
        """1 if anything blocks, else 2 if a check did not run, else 0."""

        if any(item.blocks for item in self.findings):
            return 1
        return 2 if self.not_run else 0


_SURROGATE = re.compile("[\ud800-\udfff]")


def displayed(text: str) -> str:
    """``text`` with a replacement character for what is no text: a byte of a path
    that is not UTF-8. Inside RIP a path keeps it (``app.review.git``)."""

    return _SURROGATE.sub("\N{REPLACEMENT CHARACTER}", text)


def impact_skipped(report: ReviewReport) -> str | None:
    """Why the impact list must not be made, or None if it may be.

    It loads a parser, and one that ends the process must not let a commit with
    a secret file through.
    """

    if any(item.finding.always_blocks for item in report.findings):
        return f"not run: {SKIPPED_FOR_SECRET}"
    return None


def impact_failed(error: Exception) -> str:
    """Only the type: the text of an error could quote code."""

    return f"the impact list did not work ({type(error).__name__})"


def safe_text(text: str) -> str:
    """Make ``text`` safe to print: no acceptance syntax, no credentials."""

    text = displayed(text)
    for token in sorted(set(credential_tokens(text)), key=len, reverse=True):
        text = text.replace(token, mask_value(token))
    return _SYNTAX.sub(_REDACTED, text)


_ESCAPED_CATEGORIES = frozenset({"Cc", "Cf", "Zl", "Zp"})


def printable(text: str) -> str:
    r"""Escape control and format characters for a terminal: C0, DEL and C1
    as ``\xNN``, others (bidi overrides, zero-width, line separators) as
    ``\u{XXXX}``. Everything else is unchanged."""

    out: list[str] = []
    for ch in displayed(text):
        if unicodedata.category(ch) not in _ESCAPED_CATEGORIES:
            out.append(ch)
        elif ord(ch) <= 0xFF:
            out.append(f"\\x{ord(ch):02x}")
        else:
            out.append(f"\\u{{{ord(ch):04x}}}")
    return "".join(out)


def terminal_text(text: str) -> str:
    """``safe_text`` for the text rendering: also escapes control characters."""

    return printable(safe_text(text))


def _where(item: ReviewedFinding) -> str:
    finding = item.finding
    if finding.line is None:
        return finding.path
    where = f"{finding.path}:{finding.line}"
    return f"{where} (removed)" if finding.side == "removed" else where


def _row(item: ReviewedFinding, width: int) -> str:
    where = terminal_text(_where(item))
    line = f"{item.finding.check_id:<8}{where:<{width}}  {terminal_text(item.finding.message)}"
    if item.self_accepted and item.reason:
        line += f' — "{terminal_text(item.reason)}"'
    return line


def _kinds(counts: dict[str, int]) -> str:
    kinds = ", ".join(terminal_text(kind) for kind in sorted(counts))
    return f"{sum(counts.values())} files ({kinds})"


def not_followed_row(item: "NotFollowed") -> str:
    # Line 0 stands for a whole file that could not be read.
    where = f"{item.path}:{item.line}" if item.line else item.path
    return f"  {terminal_text(where)}  {terminal_text(item.what)}"


def _places(report: ReviewReport) -> list[str]:
    """Files and lines that not every check looked at, by name."""

    long_lines = [f"{path}:{line}" for path, line in report.long_lines]
    judged = set(report.import_rules_and_keys)
    rows = (
        (
            "Checked by the import rules, and otherwise for keys only",
            report.import_rules_and_keys,
        ),
        ("Checked by the import rules only", report.import_rules_only),
        (
            "Checked for keys only (generated or minified)",
            [path for path in report.generated if path not in judged],
        ),
        (
            "Checked for keys only (line over 1,000 characters)",
            [place for place in long_lines if place not in judged],
        ),
    )
    return [
        f"{what}: {', '.join(map(terminal_text, places))}" for what, places in rows if places
    ]


def _gaps(report: ReviewReport) -> list[str]:
    """What the checks could not read or follow, by name."""

    out: list[str] = []
    for what, items in (
        (
            "because this clone does not have the file, now or as it was before",
            [f"  {terminal_text(path)}" for path in report.not_in_clone],
        ),
        (
            "in tests: the values of an example file, because RIP could not read it",
            [not_followed_row(item) for item in report.examples_not_read],
        ),
        (
            "by the import rules, because RIP could not follow or read it",
            [not_followed_row(item) for item in report.not_followed],
        ),
        (
            "for removed names, because RIP could not read it",
            [not_followed_row(item) for item in report.names_not_compared],
        ),
    ):
        if items:
            out.append(f"Not checked {what}:")
            out.extend(items[:_NOT_FOLLOWED_SHOWN])
        if len(items) > _NOT_FOLLOWED_SHOWN:
            out.append(f"  and {len(items) - _NOT_FOLLOWED_SHOWN} more")
    return out


def render_text(report: ReviewReport) -> str:
    out = ["rip review --staged", ""]
    open_items = [i for i in report.findings if not i.self_accepted]
    accepted_items = [i for i in report.findings if i.self_accepted]
    width = max((len(terminal_text(_where(i))) for i in report.findings), default=0)

    out.extend(_row(item, width) for item in open_items)
    if accepted_items:
        if open_items:
            out.append("")
        out.append("Self-accepted in this commit")
        out.extend(_row(item, width) for item in accepted_items)
    if report.findings:
        out.append("")
    if report.not_run:
        out.extend(
            f"Did not run: {terminal_text(item.check)} ({terminal_text(item.reason)})"
            for item in report.not_run
        )
        out.append("")

    out.append(_summary(report, len(accepted_items)))

    keys_only = {
        kind: count - report.not_read.get(kind, 0)
        for kind, count in report.not_checked.items()
        if count > report.not_read.get(kind, 0)
    }
    if keys_only:
        out.append(
            f"Checked for keys only: {_kinds(keys_only)} — no other rules for these files."
        )
    if report.not_read:
        missing = " not in this clone," if report.not_in_clone else ""
        out.append(
            f"Not checked: {_kinds(report.not_read)} — "
            f"not text,{missing} or part of RIP's own check rules."
        )
    out += _places(report)
    if report.keys_only_tests:
        out.append("In test files, only quoted or assigned values are checked for keys.")

    out += _gaps(report)

    if any(i.finding.always_blocks for i in report.findings):
        out.append("A staged secret file blocks the commit in every mode.")
    if not report.blocking_requested:
        if report.exit_code == 0:
            out.append(
                "Warn mode: nothing was blocked. Use --block to stop commits on findings."
            )
        else:
            out.append(
                "Warn mode: only staged secret files block. "
                "Use --block to stop commits on other findings."
            )
    out.append("These checks catch common forms only; see `rip review --help`.")
    return "\n".join(out) + "\n"


def _summary(report: ReviewReport, accepted: int) -> str:
    total = len(report.findings)
    informational = sum(1 for i in report.findings if i.finding.informational)
    summary = f"{total} {'finding' if total == 1 else 'findings'}"
    if informational:
        summary += f" ({informational} informational)"
    if accepted:
        summary += f", {accepted} self-accepted"
    return (
        f"{summary}. Checked {report.checked_files} files, "
        f"{report.changed_lines} changed lines in {report.seconds:.2f} s."
    )


def _unread_json(item: "NotFollowed") -> dict[str, str]:
    return {"path": safe_text(item.path), "what": safe_text(item.what)}


def render_json(report: ReviewReport, extra: dict[str, object] | None = None) -> str:
    """The report as JSON; ``extra`` adds keys beside it (the model's opinion)."""

    data: dict[str, object] = {
        "findings": [
            {
                "check_id": item.finding.check_id,
                "path": safe_text(item.finding.path),
                "line": item.finding.line,
                "side": item.finding.side,
                "message": safe_text(item.finding.message),
                "informational": item.finding.informational,
                "accepted": item.accepted,
                "self_accepted": item.self_accepted,
                "reason": safe_text(item.reason) if item.reason is not None else None,
                "blocks": item.blocks,
            }
            for item in report.findings
        ],
        "checked_files": report.checked_files,
        "changed_lines": report.changed_lines,
        "not_checked": dict(report.not_checked),
        "not_read": dict(report.not_read),
        "generated": [safe_text(path) for path in report.generated],
        "long_lines": [
            {"path": safe_text(path), "line": line} for path, line in report.long_lines
        ],
        "long_lines_skipped": report.long_lines_skipped,
        "keys_only_tests": report.keys_only_tests,
        "import_rules_and_keys": [safe_text(place) for place in report.import_rules_and_keys],
        "import_rules_only": [safe_text(path) for path in report.import_rules_only],
        "not_run": [
            {"check": safe_text(item.check), "reason": safe_text(item.reason)}
            for item in report.not_run
        ],
        "not_followed": [
            _unread_json(item) | {"line": item.line or None} for item in report.not_followed
        ],
        "names_not_compared": [_unread_json(item) for item in report.names_not_compared],
        "examples_not_read": [_unread_json(item) for item in report.examples_not_read],
        "not_in_clone": [safe_text(path) for path in report.not_in_clone],
        "notes": report.notes,
        "seconds": round(report.seconds, 3),
        "blocking_requested": report.blocking_requested,
        "exit_code": report.exit_code,
        **(extra or {}),
    }
    text = json.dumps(data, indent=2, ensure_ascii=False)
    # json escapes C0 itself; DEL, C1 and format characters (bidi overrides)
    # get standard \u escapes too, which decode back to the same strings.
    escaped = "".join(
        json.dumps(ch)[1:-1]
        if ord(ch) >= 0x7F and unicodedata.category(ch) in _ESCAPED_CATEGORIES
        else ch
        for ch in text
    )
    return escaped + "\n"
