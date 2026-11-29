"""The review result and its two renderings, text and JSON.

Nothing here prints the acceptance syntax, and secret-looking values are
masked even inside a note's reason.
"""

import json
import re
from dataclasses import dataclass

from app.review.models import Finding
from app.review.values import credential_tokens, mask_value

_SYNTAX = re.compile(r"rip\s*:\s*accepted", re.IGNORECASE)
_REDACTED = "[acceptance syntax removed]"


@dataclass(frozen=True)
class ReviewedFinding:
    finding: Finding
    accepted: bool
    self_accepted: bool
    reason: str | None
    blocks: bool


@dataclass(frozen=True)
class ReviewReport:
    findings: tuple[ReviewedFinding, ...]
    checked_files: int
    changed_lines: int
    not_checked: dict[str, int]
    notes: int
    seconds: float
    blocking_requested: bool = False

    @property
    def exit_code(self) -> int:
        return 1 if any(item.blocks for item in self.findings) else 0


def _safe(text: str) -> str:
    """Make ``text`` safe to print: no acceptance syntax, no credentials."""

    for token in sorted(set(credential_tokens(text)), key=len, reverse=True):
        text = text.replace(token, mask_value(token))
    return _SYNTAX.sub(_REDACTED, text)


def _where(item: ReviewedFinding) -> str:
    finding = item.finding
    if finding.line is None:
        return finding.path
    where = f"{finding.path}:{finding.line}"
    return f"{where} (removed)" if finding.side == "removed" else where


def _row(item: ReviewedFinding, width: int) -> str:
    where = _safe(_where(item))
    line = f"{item.finding.check_id:<8}{where:<{width}}  {_safe(item.finding.message)}"
    if item.self_accepted and item.reason:
        line += f' — "{_safe(item.reason)}"'
    return line


def render_text(report: ReviewReport) -> str:
    out = ["rip review --staged", ""]
    open_items = [i for i in report.findings if not i.self_accepted]
    accepted_items = [i for i in report.findings if i.self_accepted]
    width = max((len(_safe(_where(i))) for i in report.findings), default=0)

    out.extend(_row(item, width) for item in open_items)
    if accepted_items:
        if open_items:
            out.append("")
        out.append("Self-accepted in this commit")
        out.extend(_row(item, width) for item in accepted_items)
    if report.findings:
        out.append("")

    total = len(report.findings)
    informational = sum(1 for i in report.findings if i.finding.informational)
    noun = "finding" if total == 1 else "findings"
    summary = f"{total} {noun}"
    if informational:
        summary += f" ({informational} informational)"
    if accepted_items:
        summary += f", {len(accepted_items)} self-accepted"
    out.append(
        f"{summary}. Checked {report.checked_files} files, "
        f"{report.changed_lines} changed lines in {report.seconds:.2f} s."
    )

    skipped = sum(report.not_checked.values())
    if skipped:
        kinds = ", ".join(sorted(report.not_checked))
        out.append(
            f"Not checked: {skipped} files ({kinds}) — no rules for these languages."
        )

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


def render_json(report: ReviewReport) -> str:
    data = {
        "findings": [
            {
                "check_id": item.finding.check_id,
                "path": _safe(item.finding.path),
                "line": item.finding.line,
                "side": item.finding.side,
                "message": _safe(item.finding.message),
                "informational": item.finding.informational,
                "accepted": item.accepted,
                "self_accepted": item.self_accepted,
                "reason": _safe(item.reason) if item.reason is not None else None,
                "blocks": item.blocks,
            }
            for item in report.findings
        ],
        "checked_files": report.checked_files,
        "changed_lines": report.changed_lines,
        "not_checked": dict(report.not_checked),
        "notes": report.notes,
        "seconds": round(report.seconds, 3),
        "blocking_requested": report.blocking_requested,
        "exit_code": report.exit_code,
    }
    return json.dumps(data, indent=2, ensure_ascii=False)
