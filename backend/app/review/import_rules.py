"""The project's import rules, checked in a review and by ``rip boundaries``.

``app.graph`` reads the imports, follows them and applies the rules. This
module hands it the right versions of the files, from git, and turns its
answers into findings. The graph code is imported only when there is a rules
file, so a project without one pays for a single git call.
"""

from collections.abc import Collection, Iterable
from dataclasses import dataclass, field, replace
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING

from app.review.diff import FileDiff
from app.review.git import StagedPath, repo_root
from app.review.index_files import (
    A_LINK,
    MAX_SOURCE_BYTES,
    NOT_TEXT,
    TOO_LARGE,
    is_text,
    indexed_paths,
)
from app.review.models import Finding
from app.review.report import (
    SKIPPED_FOR_SECRET,
    NotRun,
    not_followed_row,
    terminal_text,
)
from app.review.secrets import check_secret_files
from app.review.source_files import NoText, SourceFiles, Sources, is_source

if TYPE_CHECKING:
    from app.graph.resolver import ImportEdge, NotFollowed, Resolved
    from app.graph.rules import Rule, Rules

CHECK_NAME = "import rules"

RULES_FILE = "rip-rules.toml"
"""As in ``app.graph.rules``, which can't be asked: it loads the TOML parser."""

_NO_ACTIVE_RULE = f"{RULES_FILE} has no active rule"
_NO_PARSER = NotRun("import rules for TypeScript", "the parser could not load")
_NO_SOURCE = "no Python, TypeScript or JavaScript file"
_PARTLY_READ = "read only in part, so an import may be missing"
_OLD_UNREAD = "the version before this change could not be read ({}), so an import may not be new"


@dataclass(frozen=True)
class RuleCheck:
    findings: list[Finding] = field(default_factory=list)
    not_followed: "list[NotFollowed]" = field(default_factory=list)
    not_run: list[NotRun] = field(default_factory=list)
    judged: frozenset[str] = frozenset()
    """The changed files that were read and that a rule is about."""


@dataclass(frozen=True)
class BoundariesReport:
    """What ``rip boundaries`` found in all tracked files."""

    has_rules_file: bool = True
    checked: tuple[tuple[str, int], ...] = ()
    """Each rule's name, and how many files were checked against it."""
    broken: tuple[Finding, ...] = ()
    broken_rules: int = 0
    problems: tuple[str, ...] = ()
    """What is wrong with the rules file itself."""
    not_read: "tuple[NotFollowed, ...]" = ()
    unchecked: bool = False
    """Whether a rule is about one of the files in ``not_read``."""
    partly_read: tuple[str, ...] = ()
    """The files with code the parser skipped. The rest of them was checked."""
    not_followed: "tuple[NotFollowed, ...]" = ()
    alias_problems: "tuple[NotFollowed, ...]" = ()
    """What is wrong with the files that give TypeScript its import names."""
    not_run: tuple[NotRun, ...] = ()

    @property
    def exit_code(self) -> int:
        """1 for a broken rule, else 2 if anything could look like a pass and
        is not, else 0."""

        if self.broken:
            return 1
        incomplete = self.problems or self.unchecked or self.not_run
        return 2 if not self.has_rules_file or incomplete else 0


# --- in a review --------------------------------------------------------------


def check_import_rules(
    repo: Path,
    staged: list[StagedPath],
    files: list[FileDiff],
    sources: "Sources | None" = None,
) -> RuleCheck:
    """What the staged change does to the rules, and which imports now break one.

    An import is reported only if it did not break a rule before this change.
    ``sources`` is given if another check reads the same files.
    """

    rules_changed = any(_touches_rules_file(item) for item in staged)

    sources = sources or Sources(repo, staged)

    if not rules_changed and RULES_FILE not in indexed_paths(sources.listing()):
        return RuleCheck()

    # A deleted secret file blocks nothing, so it must not hide anything either.
    if check_secret_files(staged):
        return RuleCheck(not_run=[NotRun(CHECK_NAME, SKIPPED_FOR_SECRET)])

    from app.graph.rules import Rules, loosened

    change = _changed(staged)
    index, head = _versions(sources, change, rules_changed)
    findings: list[Finding] = []
    new = Rules((), ())

    if RULES_FILE not in change.deleted | change.renames.keys():
        new = _parsed(index.read(RULES_FILE))
        findings = _rules_file_findings(new, index.paths)

    old = new
    not_run: list[NotRun] = []
    if head and rules_changed:
        old, not_run = _rules_before(head)

    if not old.rules and not new.rules:
        return RuleCheck(findings, not_run=not_run)

    after = index.follow(change.sources)
    broken, unsure = _new_violations(change, index, head, after, old, new)

    if head and rules_changed:
        names = loosened(old, new, head.paths, change.renames, change.deleted)
        findings = [*map(_loosened_rule, names), *findings]

    if index.lacks_parser or (head and head.lacks_parser):
        not_run.append(_NO_PARSER)

    return RuleCheck(
        [*_broken_imports(broken, _added_lines(files)), *findings],
        _in_order([*_not_checked(index, after), *unsure]),
        not_run,
        frozenset(
            path for path in change.sources if index.syntax(path) and _is_ruled(path, old, new)
        ),
    )


def _versions(
    sources: "Sources", change: "_Change", rules_changed: bool
) -> "tuple[SourceFiles, SourceFiles | None]":
    """The staged version, and the one before if there is something to compare."""

    index = sources.version("index", [RULES_FILE, *change.sources])

    if not change.old_sources and not rules_changed:
        return index, None

    return index, sources.version("HEAD", [RULES_FILE, *change.old_sources.values()])


def _is_ruled(path: str, old: "Rules", new: "Rules") -> bool:
    from app.graph.rules import is_about

    return any(is_about(rule, path) for rule in old.rules + new.rules)


def _new_violations(
    change: "_Change",
    index: "SourceFiles",
    head: "SourceFiles | None",
    after: "Resolved",
    old: "Rules",
    new: "Rules",
) -> "tuple[list[tuple[Rule, ImportEdge]], list[NotFollowed]]":
    """The imports this change made wrong, and the files where RIP can't be sure."""

    from app.graph.edges import NotFollowed
    from app.graph.rules import new_violations

    # Not needed without a rules file, and loading it takes time too.
    from app.review.old_imports import is_configuration_broken, named_before

    if head is None:
        return new_violations((), after.edges, old, new, change.renames), []

    before = head.follow(change.old_sources.values())
    broken = new_violations(before.edges, after.edges, old, new, change.renames)
    suspects = {
        path: old_path
        for path in {edge.path for _, edge in broken}
        if (old_path := change.old_sources.get(path)) in head.paths
    }
    named = {
        path: named_before(
            now,
            head.syntax(old_path),
            head.text(old_path),
            before.edges,
            partial(is_configuration_broken, old_path, head.paths, head.text),
        )
        for path, old_path in suspects.items()
        if (now := index.syntax(path))
    }
    renamed_from = {now: was for was, now in change.renames.items()}
    # Judged like the other old imports, so moving a file still counts.
    hidden = [
        replace(
            edge,
            path=suspects[edge.path],
            target=renamed_from.get(edge.target, edge.target),
        )
        for _, edge in broken
        if (edge.line, edge.end_line, edge.name) in named.get(edge.path, ())
    ]

    if hidden:
        edges = [*before.edges, *hidden]
        broken = new_violations(edges, after.edges, old, new, change.renames)

    return broken, [
        NotFollowed(path, 0, _OLD_UNREAD.format(reason))
        for path in {edge.path for _, edge in broken}
        if (reason := head.why_unread(suspects.get(path)))
    ]


@dataclass(frozen=True)
class _Change:
    renames: dict[str, str]
    """Old path to new path."""
    deleted: set[str]
    sources: list[str]
    """The changed files to judge, as they are staged."""
    old_sources: dict[str, str]
    """The path each changed source file had before; an added file had none."""


def _changed(staged: list[StagedPath]) -> _Change:
    deleted = {item.path for item in staged if item.status.startswith("D")}

    return _Change(
        renames={
            item.old_path: item.path
            for item in staged
            if item.old_path is not None and item.status.startswith("R")
        },
        deleted=deleted,
        sources=[
            item.path for item in staged if item.path not in deleted and is_source(item.path)
        ],
        # An added file or a copy has no earlier version.
        old_sources={
            item.path: path
            for item in staged
            if item.status[0] not in "ACD" and is_source(path := item.old_path or item.path)
        },
    )


def _rules_before(head: "SourceFiles") -> "tuple[Rules, list[NotRun]]":
    """The rules as they were, or none and why nobody can say what they forbade."""

    from app.graph.rules import Rules, parse_rules

    text = head.read(RULES_FILE) if RULES_FILE in head.paths else ""

    if isinstance(text, NoText):
        reason = f"the {RULES_FILE} before this change could not be read: {text.reason}"
        return Rules((), ()), [NotRun(CHECK_NAME, reason)]

    return parse_rules(text), []


def _not_checked(index: "SourceFiles", after: "Resolved") -> "list[NotFollowed]":
    """What a review could not read or follow, a problem with the aliases included."""

    from app.graph.edges import NotFollowed

    return [
        *index.not_read,
        *(NotFollowed(path, 0, _PARTLY_READ) for path in index.partly_read),
        *index.alias_problems,
        *after.not_followed,
    ]


def _touches_rules_file(item: StagedPath) -> bool:
    return item.path == RULES_FILE or (
        item.old_path == RULES_FILE and item.status.startswith("R")
    )


def _added_lines(files: Iterable[FileDiff]) -> set[tuple[str, int]]:
    return {
        (file.path, line.number)
        for file in files
        for hunk in file.hunks
        for line in hunk.lines
        if line.side == "added"
    }


# --- rip boundaries -------------------------------------------------------------


def check_everything(repo: Path) -> BoundariesReport:
    """Judge every tracked file by the rules file in the working copy."""

    root = repo_root(repo)
    rules_path = root / RULES_FILE

    # A link counts as a file here, so that it is named and not followed.
    if not rules_path.is_symlink() and not rules_path.exists():
        return BoundariesReport(has_rules_file=False)

    from app.graph.rules import broken, is_about

    rules = _parsed(_working_copy(rules_path))
    index = SourceFiles(root, "index", ())
    problems = tuple(item.message for item in _rules_file_findings(rules, index.paths))

    if not rules.rules:
        return BoundariesReport(problems=problems)

    sources = sorted(path for path in index.paths if is_source(path))
    index.load(sources)
    followed = index.follow(sources)

    broken_imports = [
        (rule, edge)
        for edge in followed.edges
        for rule in broken(rules, edge.path, edge.target)
    ]
    unread = {path for path in sources if index.syntax(path) is None}

    return BoundariesReport(
        checked=tuple(
            (rule.name, sum(is_about(rule, path) for path in sources if path not in unread))
            for rule in rules.rules
        ),
        broken=tuple(_broken_imports(broken_imports, ())),
        broken_rules=len({rule.name for rule, _ in broken_imports}),
        problems=problems,
        not_read=tuple(_in_order(index.not_read)),
        unchecked=any(is_about(rule, path) for rule in rules.rules for path in unread),
        partly_read=tuple(sorted(index.partly_read)),
        not_followed=followed.not_followed,
        alias_problems=index.alias_problems,
        not_run=(_NO_PARSER,) if index.lacks_parser else (),
    )


def _working_copy(path: Path) -> "str | NoText":
    """The rules file as it is on disk, under the same limits as a staged one.

    A link is refused: it could lead to a secret file or out of the repository.
    """

    if path.is_symlink():
        return NoText(A_LINK)
    if path.is_dir():
        return NoText("a folder")

    try:
        with path.open("rb") as file:
            content = file.read(MAX_SOURCE_BYTES + 1)
    except OSError as error:
        return NoText(f"it could not be opened ({type(error).__name__})")

    if len(content) > MAX_SOURCE_BYTES:
        return NoText(TOO_LARGE)
    return content.decode("utf-8", errors="replace") if is_text(content) else NoText(NOT_TEXT)


def create_rules_file(repo: Path) -> bool:
    """Write the commented starter file; False if there already is a rules file."""

    from app.graph.rules import STARTER

    try:
        with (repo_root(repo) / RULES_FILE).open("x", encoding="utf-8", newline="\n") as file:
            file.write(STARTER)
    except FileExistsError:
        return False
    return True


def render_boundaries(report: BoundariesReport) -> str:
    if not report.has_rules_file:
        return f'No {RULES_FILE} here. Run "rip boundaries --init" to create one.\n'

    out: list[str] = []

    if report.broken:
        places = [terminal_text(f"{item.path}:{item.line}") for item in report.broken]
        width = max(map(len, places))
        out += [
            f"{item.check_id:<8}{place:<{width}}  {terminal_text(item.message)}"
            for item, place in zip(report.broken, places, strict=True)
        ]
        out.append("")

    if report.checked:
        out.append(f"{_count(len(report.checked), 'rule')}, {report.broken_rules} broken.")
        names = [terminal_text(name) for name, _ in report.checked]
        width = max(map(len, names))
        out += [
            f"  {name:<{width}}  checked {_count(files, 'file') if files else _NO_SOURCE}"
            for name, (_, files) in zip(names, report.checked, strict=True)
        ]

    out += [f"Did not run: {item.check} ({item.reason})" for item in report.not_run]

    if report.problems:
        out.append(f"{_count(len(report.problems), 'problem')} in {RULES_FILE}:")
        out += [f"  {terminal_text(problem)}" for problem in report.problems]
    if report.not_read:
        out.append(f"{_count(len(report.not_read), 'file')} could not be read:")
        out += map(not_followed_row, report.not_read)
    if report.partly_read:
        were = "was" if len(report.partly_read) == 1 else "were"
        out.append(f"{_count(len(report.partly_read), 'file')} {were} {_PARTLY_READ}:")
        out += [f"  {terminal_text(path)}" for path in report.partly_read]
    if report.not_followed:
        out.append(f"{_count(len(report.not_followed), 'import')} could not be followed:")
        out += map(not_followed_row, report.not_followed)
    if report.alias_problems:
        problems = _count(len(report.alias_problems), "problem")
        out.append(f"{problems} in the TypeScript configuration:")
        out += map(not_followed_row, report.alias_problems)

    return "\n".join(out) + "\n"


def _count(number: int, noun: str) -> str:
    return f"{number} {noun}" if number == 1 else f"{number} {noun}s"


# --- findings -------------------------------------------------------------------


def _parsed(text: "str | NoText") -> "Rules":
    from app.graph.rules import Rules, parse_rules

    if isinstance(text, NoText):
        return Rules((), (f"{RULES_FILE} could not be read: {text.reason}",))

    return parse_rules(text)


def _rules_file_findings(rules: "Rules", paths: Collection[str]) -> list[Finding]:
    """RIP-B3: what stops the rules file, or a rule in it, from working."""

    from app.graph.rules import dead_patterns

    problems = [
        *rules.problems,
        *(f"no file matches {pattern}" for pattern in dead_patterns(rules, paths)),
    ]

    if not rules.rules and not problems:
        return [_on_rules_file("RIP-B3", _NO_ACTIVE_RULE, informational=True, can_accept=False)]

    return [_on_rules_file("RIP-B3", problem, can_accept=False) for problem in problems]


def _loosened_rule(name: str) -> Finding:
    return _on_rules_file(
        "RIP-B2",
        f'your rule "{name}" was loosened; read the change to {RULES_FILE}',
        accept_without_note=True,
    )


def _on_rules_file(
    check_id: str,
    message: str,
    *,
    informational: bool = False,
    can_accept: bool = True,
    accept_without_note: bool = False,
) -> Finding:
    return Finding(
        check_id,
        RULES_FILE,
        None,
        "file",
        message,
        informational=informational,
        can_accept=can_accept,
        accept_without_note=accept_without_note,
    )


def _broken_imports(
    broken: "Iterable[tuple[Rule, ImportEdge]]", added: Collection[tuple[str, int]]
) -> list[Finding]:
    """RIP-B1. Several names from one file on one line are one finding."""

    return list(
        dict.fromkeys(
            Finding(
                "RIP-B1",
                edge.path,
                edge.line,
                "added" if (edge.path, edge.line) in added else "current",
                f'{edge.target} is not allowed here by your rule "{rule.name}"'
                + (f" ({rule.reason})" if rule.reason else ""),
            )
            for rule, edge in broken
        )
    )


def _in_order(items: "Iterable[NotFollowed]") -> "list[NotFollowed]":
    return sorted(items, key=lambda item: (item.path, item.line))
