"""Tests for the import rules in ``rip-rules.toml``."""

import time

import pytest

from app.graph.resolver import ImportEdge
from app.graph.rules import (
    STARTER,
    Rule,
    Rules,
    broken,
    dead_patterns,
    loosened,
    matches,
    new_violations,
    parse_rules,
)

SPEC_EXAMPLE = """
[[rule]]
name = "Chat never indexes"
files = ["backend/app/chat/**"]
cannot_import = ["backend/app/indexing/indexer.py", "backend/app/indexing/service.py"]
except = []
reason = "ADR-0012"
"""


def rule(
    files: str | tuple[str, ...] = "chat/**",
    cannot_import: str | tuple[str, ...] = "index/**",
    exceptions: tuple[str, ...] = (),
    name: str = "R",
) -> Rule:
    return Rule(
        name=name,
        files=(files,) if isinstance(files, str) else files,
        cannot_import=(
            (cannot_import,) if isinstance(cannot_import, str) else cannot_import
        ),
        exceptions=exceptions,
        reason="",
    )


def rules(*items: Rule) -> Rules:
    return Rules(rules=items, problems=())


def edge(
    path: str,
    target: str,
    name: str | None = "x",
    line: int = 1,
) -> ImportEdge:
    return ImportEdge(path, target, name, line, line)


# Patterns


@pytest.mark.parametrize(
    ("pattern", "path", "expected"),
    [
        ("src/a.py", "src/a.py", True),
        ("src/a.py", "src/a.py.bak", False),
        ("src/a.py", "src/A.py", False),
        ("src/a.py", "src/axpy", False),
        ("src", "src/a.py", False),
        ("src/*.py", "src/a.py", True),
        ("src/*.py", "src/x/a.py", False),
        ("src/?.py", "src/a.py", True),
        ("src/?.py", "src/ab.py", False),
        ("src?a.py", "src/a.py", False),
        ("src/**/a.py", "src/a.py", True),
        ("src/**/a.py", "src/x/y/a.py", True),
        ("src/**/a.py", "src/x/ba.py", False),
        ("src/**", "src/a.py", True),
        ("src/**", "src/x/y/a.py", True),
        ("src/**", "src", False),
        ("src/**", "src2/a.py", False),
        ("**", "a.py", True),
        ("**", "x/y/a.py", True),
        ("**/a.py", "a.py", True),
        ("**/test_*.py", "x/y/test_b.py", True),
        ("a/**/b/**/c.py", "a/b/x/b/c.py", True),
        ("a/**/b/*/c.py", "a/b/x/b/y/c.py", True),
        ("a/**/b/**/c.py", "a/x/c.py", False),
        ("a/**/**/c.py", "a/c.py", True),
        # Only a whole name of two stars means folders.
        ("src/**.py", "src/x/a.py", False),
        ("src/**.py", "src/a.py", True),
        ("*ab*b", "aabb", True),
        ("*ab*b", "ab", False),
        # Everything else is literal.
        ("app/[id]/page.tsx", "app/[id]/page.tsx", True),
        ("app/[id]/*.tsx", "app/i/page.tsx", False),
        ("a+(b)/*", "a+(b)/c", True),
        ("src/*", "src/a\nb", True),
    ],
)
def test_matches(pattern: str, path: str, expected: bool) -> None:
    assert matches(pattern, path) is expected


def test_a_pattern_with_many_wildcards_cannot_hang() -> None:
    started = time.perf_counter()

    assert not matches("*a" * 25 + "b", "a" * 200)
    assert not matches("**/a/" * 25 + "b", "a/" * 100 + "c")
    assert time.perf_counter() - started < 1


# Parsing


def test_the_example_of_the_design_is_read() -> None:
    assert parse_rules(SPEC_EXAMPLE) == Rules(
        rules=(
            Rule(
                name="Chat never indexes",
                files=("backend/app/chat/**",),
                cannot_import=(
                    "backend/app/indexing/indexer.py",
                    "backend/app/indexing/service.py",
                ),
                exceptions=(),
                reason="ADR-0012",
            ),
        ),
        problems=(),
    )


def test_except_and_reason_are_optional() -> None:
    parsed = parse_rules(
        '[[rule]]\nname = "R"\nfiles = ["chat/**"]\ncannot_import = ["index/**"]\n'
    )

    assert parsed == rules(rule())


@pytest.mark.parametrize("text", ["", "# nothing yet\n", "\ufeff# saved by Notepad\n"])
def test_no_rule_is_not_a_problem(text: str) -> None:
    assert parse_rules(text) == Rules(rules=(), problems=())


def test_the_starter_has_one_rule_switched_off() -> None:
    assert parse_rules(STARTER) == Rules(rules=(), problems=())

    lines = STARTER.splitlines()
    example = lines[lines.index("# [[rule]]") :]
    switched_on = parse_rules("\n".join(line.removeprefix("# ") for line in example))

    assert switched_on.problems == ()
    assert len(switched_on.rules) == 1


NAME = 'name = "R"\n'
FILES = 'files = ["a"]\n'
CANNOT = 'cannot_import = ["b"]\n'


@pytest.mark.parametrize(
    ("body", "problems"),
    [
        (FILES + CANNOT, ['rule 1 has no "name"']),
        (NAME + CANNOT, ['rule "R" has no "files"']),
        (NAME + FILES, ['rule "R" has no "cannot_import"']),
        (CANNOT, ['rule 1 has no "name"', 'rule 1 has no "files"']),
        (
            NAME + FILES + 'canot_import = ["b"]\n',
            [
                'rule "R" has a key RIP does not know: "canot_import"',
                'rule "R" has no "cannot_import"',
            ],
        ),
        (
            NAME + CANNOT + 'files = "a"\n',
            ['"files" of rule "R" must be a list of paths, such as ["src/**"]'],
        ),
        (
            NAME + FILES + 'cannot_import = ["b", 3]\n',
            ['"cannot_import" of rule "R" must be a list of paths, such as ["src/**"]'],
        ),
        (
            NAME + FILES + CANNOT + 'except = "c"\n',
            ['"except" of rule "R" must be a list of paths, such as ["src/**"]'],
        ),
        (NAME + CANNOT + "files = []\n", ['"files" of rule "R" is empty']),
        (
            NAME + FILES + "cannot_import = []\n",
            ['"cannot_import" of rule "R" is empty'],
        ),
        (
            NAME + FILES + CANNOT + "reason = 12\n",
            ['"reason" of rule "R" must be text'],
        ),
        ("name = 3\n" + FILES + CANNOT, ['"name" of rule 1 must be text']),
        ('name = " "\n' + FILES + CANNOT, ['"name" of rule 1 is empty']),
    ],
)
def test_a_wrong_rule_is_named_and_left_out(body: str, problems: list[str]) -> None:
    parsed = parse_rules("[[rule]]\n" + body)

    assert parsed == Rules(rules=(), problems=tuple(problems))


def test_valid_rules_are_kept_beside_a_wrong_one() -> None:
    parsed = parse_rules(
        "[[rule]]\n" + NAME + FILES + CANNOT + '[[rule]]\nname = "S"\n' + CANNOT
    )

    assert [item.name for item in parsed.rules] == ["R"]
    assert parsed.problems == ('rule "S" has no "files"',)


def test_a_repeated_name_is_a_problem() -> None:
    parsed = parse_rules(("[[rule]]\n" + NAME + FILES + CANNOT) * 2)

    assert len(parsed.rules) == 1
    assert parsed.problems == ('rule 2 has the same "name" as an earlier rule: "R"',)


@pytest.mark.parametrize(
    ("text", "problem"),
    [
        (
            "[[rules]]\n" + NAME + FILES + CANNOT,
            'RIP does not know "rules"; every rule starts with [[rule]]',
        ),
        (
            "version = 1\n[[rule]]\n" + NAME + FILES + CANNOT,
            'RIP does not know "version"; every rule starts with [[rule]]',
        ),
        (
            "[rule]\n" + NAME + FILES + CANNOT,
            '"rule" must be written as [[rule]], with two brackets on each side',
        ),
        (
            "rule = [1]\n",
            '"rule" must be written as [[rule]], with two brackets on each side',
        ),
    ],
)
def test_anything_but_a_list_of_rules_is_a_problem(text: str, problem: str) -> None:
    assert parse_rules(text).problems == (problem,)


def test_invalid_toml_is_one_problem_with_its_line() -> None:
    parsed = parse_rules("[[rule]]\n" + NAME + "files = [\n  src\n]\n")

    assert parsed.rules == ()
    (problem,) = parsed.problems
    assert problem.startswith("rip-rules.toml is not valid TOML: ")
    assert "line 4" in problem


@pytest.mark.parametrize(
    "text",
    ["a = " + "[" * 100_000, "a = " + "9" * 5_000],
    ids=["deeply nested", "huge number"],
)
def test_toml_that_python_gives_up_on_is_a_problem(text: str) -> None:
    parsed = parse_rules(text)

    assert parsed.rules == ()
    assert len(parsed.problems) == 1


# Judging one import


def test_broken_names_every_rule_that_forbids_the_import() -> None:
    first = rule(name="first")
    second = rule(files="chat/a.py", name="second")
    other = rule(files="web/**", name="other")
    every = rules(first, second, other)

    assert broken(every, "chat/a.py", "index/b.py") == [first, second]
    assert broken(every, "chat/c.py", "index/b.py") == [first]
    assert broken(every, "chat/a.py", "core/b.py") == []


def test_a_file_in_except_may_import_what_the_rule_forbids() -> None:
    every = rules(rule(exceptions=("chat/admin/**",)))

    assert broken(every, "chat/admin/a.py", "index/b.py") == []
    assert broken(every, "chat/a.py", "index/b.py") != []


def test_a_file_never_breaks_a_rule_by_importing_itself() -> None:
    assert broken(rules(rule("**", "a/**")), "a/__init__.py", "a/__init__.py") == []


def test_dead_patterns_of_each_list_in_file_order() -> None:
    every = rules(
        rule(("chat/**", "gone/**"), ("index/a.py", "index/old.py"), ("chat/no.py",)),
        rule("chat/?.py", "Index/**", name="S"),
    )

    assert dead_patterns(every, ["chat/a.py", "index/a.py"]) == [
        '"files" of rule "R": "gone/**"',
        '"cannot_import" of rule "R": "index/old.py"',
        '"except" of rule "R": "chat/no.py"',
        '"cannot_import" of rule "S": "Index/**"',
    ]


# Imports that newly break a rule


def test_a_new_import_is_reported_once_with_the_rule_as_it_is_now() -> None:
    old = rules(rule(name="old name"))
    now = rule(name="new name")
    kept = edge("chat/a.py", "core/a.py")
    added = edge("chat/a.py", "index/b.py")

    assert new_violations([kept], [kept, added], old, rules(now), {}) == [(now, added)]


def test_another_name_from_the_same_file_is_a_new_import() -> None:
    every = rules(rule())
    before = [edge("chat/a.py", "index/b.py", "one")]
    after = [
        edge("chat/a.py", "index/b.py", "one"),
        edge("chat/a.py", "index/b.py", "two"),
    ]

    assert new_violations(before, after, every, every, {}) == [
        (every.rules[0], after[1])
    ]


def test_an_old_import_on_another_line_is_silent() -> None:
    every = rules(rule())

    assert (
        new_violations(
            [edge("chat/a.py", "index/b.py", line=1)],
            [edge("chat/a.py", "index/b.py", line=9)],
            every,
            every,
            {},
        )
        == []
    )


def test_a_file_moved_into_a_forbidden_folder_is_reported() -> None:
    every = rules(rule())
    after = edge("chat/a.py", "index/b.py")

    assert new_violations(
        [edge("web/a.py", "index/b.py")],
        [after],
        every,
        every,
        {"web/a.py": "chat/a.py"},
    ) == [(every.rules[0], after)]


def test_a_file_moved_inside_the_folder_is_silent() -> None:
    every = rules(rule())

    assert (
        new_violations(
            [edge("chat/a.py", "index/b.py")],
            [edge("chat/x/a.py", "index/b.py")],
            every,
            every,
            {"chat/a.py": "chat/x/a.py"},
        )
        == []
    )


def test_a_target_renamed_with_its_importer_and_the_rule_is_silent() -> None:
    assert (
        new_violations(
            [edge("chat/a.py", "index/b.py")],
            [edge("chat/c.py", "store/b.py")],
            rules(rule("chat/a.py", "index/b.py")),
            rules(rule("chat/c.py", "store/b.py")),
            {"chat/a.py": "chat/c.py", "index/b.py": "store/b.py"},
        )
        == []
    )


def test_a_rule_added_over_an_old_import_is_silent() -> None:
    before = edge("chat/a.py", "index/b.py")

    assert new_violations([before], [before], rules(), rules(rule()), {}) == []


def test_a_rule_added_over_an_old_import_of_a_renamed_file_is_silent() -> None:
    assert (
        new_violations(
            [edge("chat/a.py", "index/b.py")],
            [edge("chat/a.py", "store/b.py")],
            rules(),
            rules(rule(cannot_import="store/**")),
            {"index/b.py": "store/b.py"},
        )
        == []
    )


def test_a_rule_loosened_with_its_import_is_reported_by_the_old_rule() -> None:
    old = rules(rule())
    added = edge("chat/a.py", "index/b.py")

    assert new_violations([], [added], old, rules(), {}) == [(old.rules[0], added)]


def test_a_rule_loosened_by_renaming_the_target_is_reported() -> None:
    old = rules(rule(cannot_import="index/b.py"))
    added = edge("chat/a.py", "store/b.py")

    assert new_violations([], [added], old, rules(), {"index/b.py": "store/b.py"}) == [
        (old.rules[0], added)
    ]


def test_a_renamed_file_that_imports_itself_is_silent() -> None:
    every = rules(rule("**", "a/**"))

    assert (
        new_violations(
            [],
            [edge("b/__init__.py", "b/__init__.py")],
            every,
            every,
            {"a/__init__.py": "b/__init__.py"},
        )
        == []
    )


def test_a_new_file_at_the_old_path_of_its_target_is_reported() -> None:
    old = rules(rule("core/**", "core/db.py"))
    new = rules(rule("core/**", "core/store.py", ("core/db.py",)))
    added = edge("core/db.py", "core/store.py")

    assert new_violations([], [added], old, new, {"core/db.py": "core/store.py"}) == [
        (old.rules[0], added)
    ]


def test_an_old_import_whose_target_took_the_importers_path_is_silent() -> None:
    assert (
        new_violations(
            [edge("a.py", "b.py")],
            [edge("c.py", "a.py")],
            rules(),
            rules(rule("*.py", "a.py")),
            {"a.py": "c.py", "b.py": "a.py"},
        )
        == []
    )


def test_an_old_import_between_two_files_that_swap_names_is_silent() -> None:
    old = rules(rule("*.py", "b.py"))
    new = rules(rule("*.py", "a.py"))
    swap = {"a.py": "b.py", "b.py": "a.py"}
    kept = edge("b.py", "a.py")
    added = edge("b.py", "a.py", "y")

    assert new_violations([edge("a.py", "b.py")], [kept, added], old, new, swap) == [
        (new.rules[0], added)
    ]


# Rules that were loosened

HEAD = ["chat/a.py", "chat/b.py", "index/a.py", "index/b.py", "web/a.py"]


def test_a_removed_rule_is_loosened() -> None:
    old = rules(rule(), rule("web/**", name="S"))

    assert loosened(old, rules(), HEAD, {}, []) == ["R", "S"]
    assert loosened(old, rules(old.rules[0]), HEAD, {}, []) == ["S"]


@pytest.mark.parametrize(
    "new",
    [
        rule(exceptions=("chat/a.py",)),
        rule(files="chat/a.py"),
        rule(cannot_import="index/a.py"),
    ],
)
def test_a_narrower_rule_is_loosened(new: Rule) -> None:
    assert loosened(rules(rule()), rules(new), HEAD, {}, []) == ["R"]


@pytest.mark.parametrize(
    "new",
    [
        (rule(name="another name"),),
        (rule("**"),),
        (rule("chat/a.py", name="one"), rule("chat/b.py", name="two")),
        (
            rule(cannot_import="index/a.py", name="one"),
            rule(cannot_import="index/b.py", name="two"),
        ),
        # An exception that names no file of the rule changes nothing.
        (rule(exceptions=("web/a.py",)),),
    ],
)
def test_the_same_effect_in_other_words_is_silent(new: tuple[Rule, ...]) -> None:
    assert loosened(rules(rule()), rules(*new), HEAD, {}, []) == []


def test_a_split_that_loses_one_pair_is_loosened() -> None:
    new = rules(
        rule("chat/a.py", name="one"),
        rule("chat/b.py", "index/a.py", name="two"),
    )

    assert loosened(rules(rule()), new, HEAD, {}, []) == ["R"]


def test_a_renamed_path_replaced_in_the_rule_is_silent() -> None:
    old = rules(rule(cannot_import="index/b.py"))
    new = rules(rule(cannot_import="store/b.py"))
    renames = {"index/b.py": "store/b.py"}

    assert loosened(old, new, HEAD, renames, []) == []
    assert loosened(old, old, HEAD, renames, []) == ["R"]


def test_an_edited_comment_is_silent() -> None:
    old = parse_rules(SPEC_EXAMPLE)
    new = parse_rules("# Ask before changing this.\n" + SPEC_EXAMPLE)
    head = ["backend/app/chat/a.py", "backend/app/indexing/service.py"]

    assert loosened(old, rules(), head, {}, []) == ["Chat never indexes"]
    assert loosened(old, new, head, {}, []) == []


def test_a_rule_whose_files_were_deleted_is_not_loosened() -> None:
    old = rules(rule(cannot_import="index/b.py"))

    assert loosened(old, rules(), HEAD, {}, ["index/b.py"]) == []
    assert loosened(old, rules(), HEAD, {}, ["chat/a.py"]) == ["R"]


def test_a_file_that_may_now_import_only_itself_is_not_loosened() -> None:
    old = rules(rule("**", "index/a.py"))
    new = rules(rule("**", "index/a.py", ("index/a.py",)))

    assert loosened(old, new, HEAD, {}, []) == []


def test_two_swapped_names_are_followed_when_rules_are_compared() -> None:
    old = rules(rule(cannot_import="index/a.py"))
    new = rules(rule(cannot_import="index/b.py"))
    swap = {"index/a.py": "index/b.py", "index/b.py": "index/a.py"}

    assert loosened(old, new, HEAD, swap, []) == []
    assert loosened(old, old, HEAD, swap, []) == ["R"]
