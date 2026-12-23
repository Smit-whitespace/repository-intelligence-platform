"""Import rules: read ``rip-rules.toml``, and judge imports by it.

Which file may import which is the project's decision; this module only
applies it. It is given text and paths, and reads no file. Standard
library only: the commit hook loads this file.
"""

import re
import tomllib
from collections import defaultdict
from collections.abc import Collection, Iterable, Mapping
from dataclasses import dataclass
from functools import lru_cache
from typing import Any

from app.graph.resolver import ImportEdge

RULES_FILE = "rip-rules.toml"

STARTER = """\
# Import rules for this repository, checked by RIP.
#
# Each [[rule]] says which files may not import which other files:
#
#   name           what the rule is called in RIP's messages
#   files          the files the rule is about
#   cannot_import  the files they may not import
#   except         files that may do it anyway (optional)
#   reason         why the rule exists, or where that is written (optional)
#
# Paths start at the top of the repository and use "/". "*" and "?" stand for
# characters inside one name. "**" between slashes stands for any number of
# folders, so "src/**" is everything below src.
#
# To switch the example on, remove the "# " before each line and use paths of
# your own. Then run: rip boundaries
#
# [[rule]]
# name = "The core stands alone"
# files = ["src/core/**"]
# cannot_import = ["src/web/**"]
# except = ["src/core/setup.py"]
# reason = "The core must work without the web part"
"""

_KEYS = ("name", "files", "cannot_import", "except", "reason")
_REQUIRED = ("name", "files", "cannot_import")


@dataclass(frozen=True)
class Rule:
    """``files``, apart from ``exceptions``, may not import ``cannot_import``."""

    name: str
    files: tuple[str, ...]
    cannot_import: tuple[str, ...]
    exceptions: tuple[str, ...]
    """The key ``except`` in the file, which is a keyword in Python."""
    reason: str


@dataclass(frozen=True)
class Rules:
    """The valid rules of a file, and what is wrong with the others."""

    rules: tuple[Rule, ...]
    problems: tuple[str, ...]


def parse_rules(text: str) -> Rules:
    """Read the text of a rules file. Never raises: see ``Rules.problems``."""

    try:
        document = tomllib.loads(text.removeprefix("\ufeff"))
    except RecursionError:
        return Rules((), (f"{RULES_FILE} is too deeply nested to read",))
    # Wider than TOMLDecodeError: a number of thousands of digits raises
    # a plain ValueError.
    except ValueError as error:
        return Rules((), (f"{RULES_FILE} is not valid TOML: {error}",))

    problems = [
        f'RIP does not know "{key}"; every rule starts with [[rule]]'
        for key in document
        if key != "rule"
    ]
    tables = document.get("rule", [])

    if not isinstance(tables, list) or not all(
        isinstance(table, dict) for table in tables
    ):
        problems.append(
            '"rule" must be written as [[rule]], with two brackets on each side'
        )
        tables = []

    rules: list[Rule] = []
    names: set[str] = set()

    for position, table in enumerate(tables, start=1):
        wrong = _problems_of(table, position, names)

        if wrong:
            problems.extend(wrong)
        else:
            rules.append(
                Rule(
                    name=table["name"],
                    files=tuple(table["files"]),
                    cannot_import=tuple(table["cannot_import"]),
                    exceptions=tuple(table.get("except", ())),
                    reason=table.get("reason", ""),
                )
            )

        if isinstance(table.get("name"), str):
            names.add(table["name"])

    return Rules(tuple(rules), tuple(problems))


def _problems_of(
    table: dict[str, Any],
    position: int,
    earlier_names: Collection[str],
) -> list[str]:
    name = table.get("name")
    named = isinstance(name, str) and bool(name.strip())
    label = f'rule "{name}"' if named else f"rule {position}"

    problems = [
        f'{label} has a key RIP does not know: "{key}"'
        for key in table
        if key not in _KEYS
    ]

    for key in _KEYS:
        if key not in table:
            if key in _REQUIRED:
                problems.append(f'{label} has no "{key}"')
            continue

        value = table[key]

        if key in ("name", "reason"):
            if not isinstance(value, str):
                problems.append(f'"{key}" of {label} must be text')
            elif key == "name" and not named:
                problems.append(f'"name" of {label} is empty')
            elif key == "name" and value in earlier_names:
                problems.append(
                    f'rule {position} has the same "name" as an earlier rule: "{value}"'
                )
        elif not isinstance(value, list) or not all(
            isinstance(item, str) for item in value
        ):
            problems.append(
                f'"{key}" of {label} must be a list of paths, such as ["src/**"]'
            )
        # "except = []" says that there are no exceptions, which is fine.
        elif not value and key in _REQUIRED:
            problems.append(f'"{key}" of {label} is empty')

    return problems


def matches(
    pattern: str,
    path: str,
) -> bool:
    """Whether a path pattern of the rules file covers ``path``.

    ``**`` as a whole name is any number of folders, none included.
    ``*`` and ``?`` stay inside one name. The rest is literal.
    """

    if _is_exact(pattern):
        return pattern == path

    return _compiled(pattern).fullmatch(path) is not None


def _is_exact(pattern: str) -> bool:
    return "*" not in pattern and "?" not in pattern


@lru_cache(maxsize=1024)
def _compiled(pattern: str) -> re.Pattern[str]:
    """Turn a pattern into a regular expression that cannot hang.

    Between two wildcards, the first place that fits is as good as any
    later one, so an atomic group ``(?>…)`` keeps it and never retries.
    """

    names = pattern.split("/")

    if names[-1] == "**":
        names.append("*")

    # The names between one "**" and the next.
    runs: list[list[str]] = [[]]

    for name in names:
        if name == "**":
            runs.append([])
        else:
            runs[-1].append(_name_expression(name))

    first, *others = runs

    if not others:
        return re.compile("/".join(first))

    *middle, last = others

    return re.compile(
        "".join(f"{name}/" for name in first)
        + "".join(
            f"(?>(?:[^/]+/)*?{''.join(f'{name}/' for name in run)})"
            for run in middle
            if run
        )
        + "(?:[^/]+/)*"
        + "/".join(last)
    )


def _name_expression(name: str) -> str:
    first, *others = (
        "".join("[^/]" if char == "?" else re.escape(char) for char in part)
        for part in re.split(r"\*+", name)
    )

    if not others:
        return first

    *middle, last = others

    return first + "".join(f"(?>[^/]*?{part})" for part in middle) + f"[^/]*{last}"


def dead_patterns(
    rules: Rules,
    paths: Collection[str],
) -> list[str]:
    """The patterns that match none of ``paths``, each with its rule and key."""

    known = _Paths(paths)

    return [
        f'"{key}" of rule "{rule.name}": "{pattern}"'
        for rule in rules.rules
        for key, patterns in (
            ("files", rule.files),
            ("cannot_import", rule.cannot_import),
            ("except", rule.exceptions),
        )
        for pattern in patterns
        if not known.matching(pattern)
    ]


def broken(
    rules: Rules,
    path: str,
    target: str,
) -> list[Rule]:
    """The rules that forbid ``path`` to import ``target``.

    Rules are about importing another file, so a file may always import
    itself, as ``from . import x`` in an ``__init__.py`` does.
    """

    return [] if path == target else _forbidding(rules, path, target)


def is_about(
    rule: Rule,
    path: str,
) -> bool:
    """Whether the rule restricts what ``path`` may import."""

    return _any_matches(rule.files, path) and not _any_matches(rule.exceptions, path)


def _forbidding(
    rules: Rules,
    path: str,
    target: str,
) -> list[Rule]:
    """The rules whose patterns cover the two paths, even if they are equal."""

    return [
        rule
        for rule in rules.rules
        if is_about(rule, path) and _any_matches(rule.cannot_import, target)
    ]


def _any_matches(
    patterns: Iterable[str],
    path: str,
) -> bool:
    return any(matches(pattern, path) for pattern in patterns)


def new_violations(
    before: Iterable[ImportEdge],
    after: Iterable[ImportEdge],
    old: Rules,
    new: Rules,
    renames: Mapping[str, str],
) -> list[tuple[Rule, ImportEdge]]:
    """The imports that break a rule now and did not before.

    Both versions are judged by the old rules and the new ones, so a rule
    loosened in the same commit can't hide the import it was loosened
    for. ``renames`` maps old paths to new ones. An importing file is
    judged where it was in that version, so moving it into a forbidden
    folder counts; a target is looked up under the name each set of rules
    knows it by.

    An import that breaks new rules is reported with those. The old rules
    are named only when no new rule forbids it.
    """

    renamed_from = {now: was for was, now in renames.items()}

    def forward(path: str) -> str:
        return renames.get(path, path)

    def rules_broken_by(
        edge: ImportEdge,
        old_target: str,
        new_target: str,
    ) -> list[Rule]:
        # Only the real edge says whether a file imports itself. The target's
        # name in the other version may be the importer's path by chance.
        if edge.path == edge.target:
            return []

        return _forbidding(new, edge.path, new_target) or _forbidding(
            old, edge.path, old_target
        )

    already_broken = {
        (forward(edge.path), forward(edge.target), edge.name)
        for edge in before
        if rules_broken_by(edge, edge.target, forward(edge.target))
    }

    return [
        (rule, edge)
        for edge in after
        if (edge.path, edge.target, edge.name) not in already_broken
        for rule in rules_broken_by(
            edge,
            renamed_from.get(edge.target, edge.target),
            edge.target,
        )
    ]


def loosened(
    old: Rules,
    new: Rules,
    head_paths: Collection[str],
    renames: Mapping[str, str],
    deleted: Collection[str],
) -> list[str]:
    """The names of old rules that forbade an import no new rule forbids.

    Judged by effect on the files of ``HEAD`` that still exist, under
    their new names for the new rules.

    Files that the same new rules cover are alike, and so are targets.
    Comparing those few groups, rather than every file with every target,
    keeps this fast in a large repository.
    """

    gone = frozenset(deleted)
    now = {path: renames.get(path, path) for path in head_paths if path not in gone}
    # Old and new names together: most patterns are in both sets of rules.
    paths = _Paths([*now, *now.values()])

    # For each path, one bit per new rule: about this file, about this target.
    file_bits: defaultdict[str, int] = defaultdict(int)
    target_bits: defaultdict[str, int] = defaultdict(int)

    for index, rule in enumerate(new.rules):
        for path in paths.files_of(rule):
            file_bits[path] |= 1 << index
        for path in paths.targets_of(rule):
            target_bits[path] |= 1 << index

    def grouped(
        found: Iterable[str],
        bits: Mapping[str, int],
    ) -> dict[int, list[str]]:
        groups: defaultdict[int, list[str]] = defaultdict(list)

        for path in found:
            if path in now:
                groups[bits.get(now[path], 0)].append(path)

        return groups

    def is_loosened(rule: Rule) -> bool:
        targets = grouped(paths.targets_of(rule), target_bits)

        return any(
            # No new rule covers both, and it isn't one file with itself.
            not file_group & target_group and (files != those or len(files) > 1)
            for file_group, files in grouped(paths.files_of(rule), file_bits).items()
            for target_group, those in targets.items()
        )

    return [rule.name for rule in old.rules if is_loosened(rule)]


class _Paths:
    """A set of paths that looks each pattern up once."""

    def __init__(
        self,
        paths: Iterable[str],
    ) -> None:
        self._paths = frozenset(paths)
        self._matching: dict[str, frozenset[str]] = {}

    def matching(
        self,
        pattern: str,
    ) -> frozenset[str]:
        found = self._matching.get(pattern)

        if found is None:
            if _is_exact(pattern):
                found = self._paths & {pattern}
            else:
                fits = _compiled(pattern).fullmatch
                found = frozenset(path for path in self._paths if fits(path))

            self._matching[pattern] = found

        return found

    def files_of(
        self,
        rule: Rule,
    ) -> frozenset[str]:
        return self._any(rule.files) - self._any(rule.exceptions)

    def targets_of(
        self,
        rule: Rule,
    ) -> frozenset[str]:
        return self._any(rule.cannot_import)

    def _any(
        self,
        patterns: Iterable[str],
    ) -> frozenset[str]:
        return frozenset().union(*map(self.matching, patterns))
