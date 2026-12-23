"""The project's import rules, checked in a review and by ``rip boundaries``.

``app.graph`` reads the imports, follows them and applies the rules. This
module hands it the right versions of the files, from git, and turns its
answers into findings. The graph code is imported only when there is a rules
file, so a project without one pays for a single git call.
"""

from collections.abc import Collection, Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING

from app.review.diff import FileDiff
from app.review.git import StagedPath, is_secret_staged, repo_root, run_git
from app.review.index_files import (
    A_LINK,
    MAX_SOURCE_BYTES,
    NOT_TEXT,
    TOO_LARGE,
    Version,
    is_text,
    list_tracked,
    read_blobs,
)
from app.review.models import Finding
from app.review.report import (
    SKIPPED_FOR_SECRET,
    NotRun,
    not_followed_row,
    terminal_text,
)

if TYPE_CHECKING:
    from app.graph.resolver import ImportEdge, NotFollowed, Resolved
    from app.graph.rules import Rule, Rules
    from app.graph.syntax import FileSyntax

CHECK_NAME = "import rules"

RULES_FILE = "rip-rules.toml"
"""As in ``app.graph.rules``, which can't be asked: it loads the TOML parser."""

_NO_ACTIVE_RULE = f"{RULES_FILE} has no active rule"
_SOURCE_SUFFIXES = (".py",)


@dataclass(frozen=True)
class RuleCheck:
    findings: list[Finding] = field(default_factory=list)
    not_followed: "list[NotFollowed]" = field(default_factory=list)
    not_run: list[NotRun] = field(default_factory=list)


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
    not_followed: "tuple[NotFollowed, ...]" = ()

    @property
    def exit_code(self) -> int:
        """1 for a broken rule, else 2 if anything could look like a pass and
        is not, else 0."""

        if self.broken:
            return 1
        return 2 if not self.has_rules_file or self.problems or self.unchecked else 0


# --- in a review --------------------------------------------------------------


def check_import_rules(
    repo: Path, staged: list[StagedPath], files: list[FileDiff]
) -> RuleCheck:
    """What the staged change does to the rules, and which imports now break one.

    An import is reported only if it did not break a rule before this change.
    """

    rules_changed = any(_touches_rules_file(item) for item in staged)

    if not rules_changed and not _is_in_index(repo, RULES_FILE):
        return RuleCheck()

    if any(is_secret_staged(item) for item in staged):
        return RuleCheck(not_run=[NotRun(CHECK_NAME, SKIPPED_FOR_SECRET)])

    from app.graph.rules import Rules, loosened, new_violations, parse_rules

    renames = {
        item.old_path: item.path
        for item in staged
        if item.old_path is not None and item.status.startswith("R")
    }
    deleted = {item.path for item in staged if item.status.startswith("D")}
    sources = [
        item.path for item in staged if item.path not in deleted and _is_source(item.path)
    ]
    # An added file or a copy has no earlier version.
    old_sources = [
        path
        for item in staged
        if item.status[0] not in "ACD" and _is_source(path := item.old_path or item.path)
    ]

    index = _Files(repo, "index", [RULES_FILE, *sources])
    head = (
        _Files(repo, "HEAD", [RULES_FILE, *old_sources])
        if old_sources or rules_changed
        else None
    )

    findings: list[Finding] = []
    new = Rules((), ())

    if RULES_FILE not in deleted | renames.keys():
        new = _parsed(index.read(RULES_FILE))
        findings = _rules_file_findings(new, index.paths)

    old = new
    not_run: list[NotRun] = []

    if head and rules_changed:
        old_text = head.read(RULES_FILE) if RULES_FILE in head.paths else ""

        if isinstance(old_text, _NoText):
            # Nobody can say what the old rules forbade, so this is no pass.
            reason = f"the {RULES_FILE} before this change could not be read: {old_text.reason}"
            not_run.append(NotRun(CHECK_NAME, reason))
            old_text = ""

        old = parse_rules(old_text)

    if not old.rules and not new.rules:
        return RuleCheck(findings, not_run=not_run)

    after = index.follow(sources)
    before = head.follow(old_sources).edges if head else ()
    broken = new_violations(before, after.edges, old, new, renames)

    if head and rules_changed:
        names = loosened(old, new, head.paths, renames, deleted)
        findings = [*map(_loosened_rule, names), *findings]

    return RuleCheck(
        [*_broken_imports(broken, _added_lines(files)), *findings],
        _in_order([*index.not_read, *after.not_followed]),
        not_run,
    )


def _touches_rules_file(item: StagedPath) -> bool:
    return item.path == RULES_FILE or (
        item.old_path == RULES_FILE and item.status.startswith("R")
    )


def _is_in_index(repo: Path, path: str) -> bool:
    listing = run_git(repo, ["ls-files", "-z", "--", f":(literal){path}"])

    # A folder of that name would list the files below it.
    return path in listing.split("\0")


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
    index = _Files(root, "index", ())
    problems = tuple(item.message for item in _rules_file_findings(rules, index.paths))

    if not rules.rules:
        return BoundariesReport(problems=problems)

    sources = sorted(path for path in index.paths if _is_source(path))
    index.load(sources)
    followed = index.follow(sources)

    broken_imports = [
        (rule, edge)
        for edge in followed.edges
        for rule in broken(rules, edge.path, edge.target)
    ]
    unread = {item.path for item in index.not_read}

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
        not_followed=followed.not_followed,
    )


def _working_copy(path: Path) -> "str | _NoText":
    """The rules file as it is on disk, under the same limits as a staged one.

    A link is refused: it could lead to a secret file or out of the repository.
    """

    if path.is_symlink():
        return _NoText(A_LINK)
    if path.is_dir():
        return _NoText("a folder")

    try:
        with path.open("rb") as file:
            content = file.read(MAX_SOURCE_BYTES + 1)
    except OSError as error:
        return _NoText(f"it could not be opened ({type(error).__name__})")

    if len(content) > MAX_SOURCE_BYTES:
        return _NoText(TOO_LARGE)
    return content.decode("utf-8", errors="replace") if is_text(content) else _NoText(NOT_TEXT)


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
            f"  {name:<{width}}  checked {_count(files, 'file') if files else 'no Python file'}"
            for name, (_, files) in zip(names, report.checked, strict=True)
        ]

    if report.problems:
        out.append(f"{_count(len(report.problems), 'problem')} in {RULES_FILE}:")
        out += [f"  {terminal_text(problem)}" for problem in report.problems]
    if report.not_read:
        out.append(f"{_count(len(report.not_read), 'file')} could not be read:")
        out += map(not_followed_row, report.not_read)
    if report.not_followed:
        out.append(f"{_count(len(report.not_followed), 'import')} could not be followed:")
        out += map(not_followed_row, report.not_followed)

    return "\n".join(out) + "\n"


def _count(number: int, noun: str) -> str:
    return f"{number} {noun}" if number == 1 else f"{number} {noun}s"


# --- findings -------------------------------------------------------------------


def _parsed(text: "str | _NoText") -> "Rules":
    from app.graph.rules import Rules, parse_rules

    if isinstance(text, _NoText):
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


# --- reading --------------------------------------------------------------------


@dataclass(frozen=True)
class _NoText:
    """Why a file could not be read."""

    reason: str


class _Files:
    """The source files of one version of the repository, read in few git calls.

    ``paths`` holds every tracked name, also of files RIP never reads: a rule
    can be about them, and an import can reach them.
    """

    def __init__(self, repo: Path, version: Version, wanted: Collection[str]) -> None:
        self._repo = repo
        tracked = list_tracked(repo, version)
        self._blobs = tracked.blobs
        self.paths = tracked.blobs.keys() | tracked.refused.keys()
        self._texts: dict[str, str] = {}
        self._reasons = dict(tracked.refused)
        self._syntax: dict[str, FileSyntax | None] = {}
        self._asked: set[str] = set()
        self.not_read: list[NotFollowed] = []

        self.load(wanted)

    def read(self, path: str) -> str | _NoText:
        """The text of a path in ``paths`` that was loaded, or why it has none."""

        text = self._texts.get(path)
        return _NoText(self._reasons[path]) if text is None else text

    def load(self, paths: Collection[str]) -> None:
        found = read_blobs(
            self._repo, {path: self._blobs[path] for path in paths if path in self._blobs}
        )
        self._texts |= found.texts
        self._reasons |= found.left_out
        self._parse(path for path in paths if _is_source(path))

    def follow(self, paths: Iterable[str]) -> "Resolved":
        """The imports of ``paths``, which were loaded before.

        The resolver asks for an ``__init__.py`` that may pass a name on. All it
        asks for are read together and it starts again, because one git call for
        each would slow the hook down.
        """

        from app.graph.resolver import Resolved, Resolver

        files = [syntax for path in paths if (syntax := self._syntax.get(path))]

        while True:
            resolver = Resolver(self.paths, self._known)
            found = [resolver.resolve(syntax) for syntax in files]

            if not self._asked:
                return Resolved(
                    tuple(edge for item in found for edge in item.edges),
                    tuple(miss for item in found for miss in item.not_followed),
                )

            self.load(self._asked)
            self._asked = set()

    def _known(self, path: str) -> "FileSyntax | None":
        if path not in self._syntax:
            self._asked.add(path)

        return self._syntax.get(path)

    def _parse(self, paths: Iterable[str]) -> None:
        from app.graph.resolver import NotFollowed
        from app.graph.syntax import Unreadable

        for path in paths:
            self._syntax[path] = None

            # In a merge conflict, a staged path may be missing from HEAD.
            if path not in self.paths:
                continue

            text = self.read(path)

            try:
                if isinstance(text, _NoText):
                    raise Unreadable(text.reason)
                self._syntax[path] = _syntax(path, text)
            except Unreadable as error:
                self.not_read.append(NotFollowed(path, 0, error.reason))


def _is_source(path: str) -> bool:
    return path.endswith(_SOURCE_SUFFIXES)


def _syntax(path: str, text: str) -> "FileSyntax":
    """Read one source file. A further language is one more branch here."""

    from app.graph.python_reader import read_python

    return read_python(path, text)


def _in_order(items: "Iterable[NotFollowed]") -> "list[NotFollowed]":
    return sorted(items, key=lambda item: (item.path, item.line))
