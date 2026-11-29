"""Classify a staged path: test, example or code file, or excluded.

RIP's own check rules, evaluation corpus and their tests deliberately
contain fake secrets, skips and suppressions, so they are excluded.
"""

from dataclasses import dataclass
from fnmatch import fnmatchcase
from pathlib import PurePosixPath

from app.core.security.secret_files import is_example_name
from app.review.diff import FileDiff

_CODE_SUFFIXES = frozenset({".py", ".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs"})
_EXCLUDED_PREFIXES = (
    "backend/app/review/",
    "backend/eval/review/",
    "backend/tests/review/",
)
_TEST_NAME_PATTERNS = ("test_*.py", "*_test.py", "*.test.*", "*.spec.*")
_TEST_DIRS = frozenset({"tests", "__tests__"})


@dataclass(frozen=True)
class PathClass:
    is_test: bool
    is_example: bool
    is_code: bool
    is_excluded: bool


def classify_path(path: str) -> PathClass:
    pure = PurePosixPath(path)
    name = pure.name
    is_test = bool(_TEST_DIRS.intersection(pure.parts[:-1])) or any(
        fnmatchcase(name, pattern) for pattern in _TEST_NAME_PATTERNS
    )
    return PathClass(
        is_test=is_test,
        is_example=is_example_name(name),
        is_code=pure.suffix in _CODE_SUFFIXES,
        is_excluded=path.startswith(_EXCLUDED_PREFIXES),
    )


_GENERATED_SUFFIXES = (".min.js", ".min.mjs", ".min.cjs", ".min.css")
_GENERATED_DIRS = frozenset({"dist", "build"})
MAX_LINE = 1000
"""Added lines longer than this are skipped one by one by the code checks."""


def is_generated_path(path: str) -> bool:
    """Minified or build-output files, judged by path alone.

    A file is generated if its name ends in ``.min.js``, ``.min.mjs``,
    ``.min.cjs`` or ``.min.css``, or if it sits under a ``dist/`` or
    ``build/`` directory. The directory rule never applies to test files:
    ``build/tests/test_x.py`` is a test someone wrote. The code checks skip
    generated files; the secret checks do not.
    """

    pure = PurePosixPath(path)
    if pure.name.lower().endswith(_GENERATED_SUFFIXES):
        return True
    if classify_path(path).is_test:
        return False
    return bool(_GENERATED_DIRS.intersection(pure.parts[:-1]))


def is_long_line(text: str) -> bool:
    """An added line over 1,000 characters, almost always bundled or generated
    output. The code checks skip that line only; the rest of the file is still
    checked, and removed lines are judged as usual."""

    return len(text) > MAX_LINE


def long_added_lines(file: FileDiff) -> list[int]:
    """Staged line numbers of the added lines over 1,000 characters."""

    return [
        line.number
        for hunk in file.hunks
        for line in hunk.lines
        if line.side == "added" and is_long_line(line.text)
    ]
