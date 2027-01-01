"""The work on a large file must not grow with the square of its length."""

from collections.abc import Callable, Mapping

import pytest

from app.graph.guards import Guards, Version
from app.graph.python_reader import read_python
from app.graph.python_star_names import StarNames, following
from app.graph.removed import dropped_names, removed_definitions
from app.graph.resolver import Resolver
from app.graph.syntax import FileSyntax
from app.graph.typescript_reader import read_typescript
from tests.graph.steps import grows_in_step

Work = Callable[[], object]


def lines(text: str, count: int) -> str:
    return "".join(f"{text.format(number)}\n" for number in range(count))


def read(files: Mapping[str, str]) -> dict[str, FileSyntax]:
    return {path: read_python(path, text) for path, text in files.items()}


def compared(old: str, new: str, *, is_python: bool = True) -> Work:
    def parsed(text: str) -> FileSyntax:
        return (
            read_python("app/a.py", text)
            if is_python
            else read_typescript("src/a.ts", text)
        )

    before, now = parsed(old), parsed(new)

    return lambda: (dropped_names(before, now), removed_definitions(before, now))


@pytest.mark.parametrize(
    "work",
    [
        # Imports next to functions, none of them left.
        lambda size: compared(
            lines("from app.b import n{}", size) + lines("def f{}(): ...", size),
            "",
        ),
        # One line out of an __init__.py.
        lambda size: compared(
            lines("from app.b import n{}", size),
            lines("from app.b import n{}", size - 1),
        ),
        lambda size: compared(lines("N{} = 1", size), lines("N{} = 1", size - 1)),
        lambda size: compared(
            lines("from app.m{} import *", size),
            lines("from app.m{} import *", size - 1),
        ),
        lambda size: compared(
            lines("export const n{} = 1", size),
            lines("export const n{} = 1", size - 1),
            is_python=False,
        ),
        lambda size: compared(
            lines('export {{ n{} }} from "./b"', size),
            lines('export {{ n{} }} from "./b"', size - 1),
            is_python=False,
        ),
    ],
)
def test_comparing_two_versions(work: Callable[[int], Work]) -> None:
    assert grows_in_step(work)


def resolving(files: Mapping[str, str]) -> Work:
    known = read(files)

    return lambda: Resolver(known, known.get).resolve(known["app/user.py"])


@pytest.mark.parametrize(
    "package",
    [
        lambda size: {"app/__init__.py": lines("from app.b import n{}", size)},
        lambda size: {
            "app/__init__.py": lines("from app.m{} import *", size),
            **{f"app/m{number}.py": f"n{number} = 1\n" for number in range(size)},
        },
    ],
)
def test_following_many_names_of_one_package(
    package: Callable[[int], dict[str, str]],
) -> None:
    def work(size: int) -> Work:
        return resolving(
            {
                "app/b.py": lines("n{} = 1", size),
                **package(size),
                "app/user.py": lines("from app import n{}", size),
            },
        )

    assert grows_in_step(work)


def starred(size: int, *, is_deep: bool) -> dict[str, str]:
    """A package with many ``import *``, and a file with all its names."""

    return {
        "app/t.py": lines("n{} = 1", size),
        "app/__init__.py": "from app.t import *\n" + lines("from app.m{} import *", size),
        **{
            f"app/m{number}.py": "from app.deep import *\n" if is_deep else "x = 1\n"
            for number in range(size)
        },
        "app/deep.py": "y = 1\n",
        "app/user.py": "".join(
            f"try:\n    from app import n{number}\nexcept ImportError:\n    pass\n"
            for number in range(size)
        ),
    }


@pytest.mark.parametrize("is_deep", [False, True])
def test_guarded_imports_against_import_stars(is_deep: bool) -> None:
    def work(size: int) -> Work:
        before = read(starred(size, is_deep=is_deep))
        now = {**before, "app/t.py": read_python("app/t.py", "")}

        def ask() -> None:
            guards = Guards(Version(before, before.get), Version(now, now.get))

            for number in range(size):
                assert guards.goes_on_without("app/user.py", "app/t.py", f"n{number}")

        return ask

    assert grows_in_step(work)


@pytest.mark.parametrize("is_deep", [False, True])
def test_names_that_an_import_star_may_bring(is_deep: bool) -> None:
    def work(size: int) -> Work:
        files = read({**starred(size, is_deep=is_deep), "app/t.py": ""})

        def ask() -> None:
            follow = following(files, files.get)
            names = StarNames(files, files.get, follow, follow)

            for number in range(size):
                assert not names.may_have("app/__init__.py", f"n{number}")

        return ask

    assert grows_in_step(work)
