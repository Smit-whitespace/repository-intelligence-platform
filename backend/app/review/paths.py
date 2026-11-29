"""Classify a staged path: test, example or code file, or excluded.

RIP's own check rules, evaluation corpus and their tests deliberately
contain fake secrets, skips and suppressions, so they are excluded.
"""

from dataclasses import dataclass
from fnmatch import fnmatchcase
from pathlib import PurePosixPath

from app.core.security.secret_files import is_example_name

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
