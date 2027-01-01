"""Tests for files that go on without an import that a change broke."""

import subprocess
import sys
import time
from collections.abc import Mapping
from pathlib import Path

import pytest

from app.graph.guards import Guards, Version
from app.graph.python_reader import read_python

BACKEND = Path(__file__).parents[2]

T = "def count(n): ...\ndef other(n): ...\nclass Foo:\n    def m(self): ...\n"
NO_COUNT = T.replace("def count(n): ...\n", "")
FRONT = "from app.t import count, other\n"


def version(files: Mapping[str, str | None]) -> Version:
    known = {
        path: read_python(path, text)
        for path, text in files.items()
        if text is not None
    }

    return Version(known, known.get)


def goes_on(
    user: str,
    change: Mapping[str, str | None] | None = None,
    *,
    target: str = "app/t.py",
    name: str | None = "count",
    **files: str,
) -> bool:
    before = {
        "app/__init__.py": "",
        "app/t.py": T,
        "app/front.py": FRONT,
        "app/top.py": "from app import front\n",
        "app/far.py": "from unknown import count\n",
        **{f"app/{path}.py": text for path, text in files.items()},
        "app/user.py": user,
    }
    change = {"app/t.py": NO_COUNT} if change is None else change

    return Guards(
        version(before),
        version({**before, **change}),
    ).goes_on_without("app/user.py", target, name)


def guarded(statement: str, handler: str = "except ImportError") -> str:
    return f"try:\n    {statement}\n{handler}:\n    count = None\n"


COUNT = guarded("from app.t import count")
GONE = {"app/t.py": None}


@pytest.mark.parametrize(
    "user",
    [
        COUNT,
        guarded("from app.t import count as c"),
        # Whatever a line says, it can only use the guarded import.
        COUNT + "alias = count\nprint('app.t.count', alias(1))\n",
        # Through other files.
        guarded("from app.front import count"),
        COUNT + guarded("from app.front import count as c"),
        # These lead to something else.
        COUNT + "from app.t import other\nother(1)\n",
        COUNT + "from app.front import other\nimport app\n",
        COUNT + "import app.far\nfrom app import far as f\nf.count(1)\n",
        COUNT + "from unknown import count\n",
    ],
)
def test_every_import_of_the_name_is_guarded_and_fails(user: str) -> None:
    assert goes_on(user)


@pytest.mark.parametrize(
    "user",
    [
        # None, or no guard.
        "x = 1\n",
        "from app.t import count\n",
        # Another import has no guard. How the lines use it says nothing.
        COUNT + "import app.t\ncount = app.t.count(1)\n",
        COUNT + "import app.t\napp.t.count(count=1)\n",
        COUNT + "import app.t\nprint('count', app.t.count(1))\n",
        COUNT + "import app.t\napp.t.count(1)  # count\n",
        COUNT + "import app.t\n",
        COUNT + "import app.t as z\nz.count(1)\n",
        COUNT + "from app import t\nt.count(1)\n",
        COUNT + "from app.t import *\n",
        COUNT + "import app\napp.t.count(1)\n",
        COUNT + "\ndef f():\n    from app.t import count\n    count(1)\n",
        COUNT + "from app.front import count as c\nc(1)\n",
        COUNT + "from app.front import *\n",
        COUNT + "import app.front\napp.front.count(1)\n",
        COUNT + "from app import front as f\nf.count(1)\n",
        # What a file does with a module can't be seen in full.
        COUNT + "import app.front\n",
        COUNT + "import app.front\nf = app.front\nf.count(1)\n",
        COUNT + "import app.front\n(m := app.front).count(1)\n",
        COUNT + "import app.front\nsetattr(app.front, 'count', 1)\n",
        COUNT + "from app import front\ng = front\ng.count(1)\n",
        COUNT + "import app.front as f\ng = f\n",
        COUNT + "import app.top\ng = app.top\n",
        COUNT + "from app import top\ng = top\n",
        COUNT + "from app.top import *\nfront.count(1)\n",
        # The guarded import itself still works.
        guarded("import app.t") + "app.t.count(1)\n",
        guarded("import app.t as z") + "z.count(1)\n",
        guarded("from app import t") + "t.count(1)\n",
        guarded("from app.t import *") + "count(1)\n",
        guarded("import app.front") + "app.front.count(1)\n",
        # An unrelated name of the same file.
        guarded("from app.t import other"),
        # It leads nowhere near.
        guarded("from app.front import never"),
    ],
)
def test_an_import_that_is_not_guarded_or_does_not_fail(user: str) -> None:
    assert not goes_on(user)


def test_a_method_is_never_missed_by_an_import() -> None:
    user = guarded("from app.t import Foo") + "Foo().m()\n"
    change = {"app/t.py": T.replace("    def m(self): ...", "    x = 1")}

    assert not goes_on(user, change, name="Foo")
    assert goes_on(user, {"app/t.py": "x = 1\n"}, name="Foo")


@pytest.mark.parametrize("name", ["count", None])
@pytest.mark.parametrize(
    ("user", "expected"),
    [
        (COUNT, True),
        (guarded("import app.t"), True),
        (guarded("import app.t as z") + "z.count(1)\n", True),
        (guarded("from app import t") + "t.count(1)\n", True),
        (guarded("from app.t import *"), True),
        (guarded("from app.front import count"), True),
        (COUNT + "import app.t\n", False),
        (COUNT + "from app.front import count as c\n", False),
        ("import app.t\n", False),
    ],
)
def test_the_file_is_gone(user: str, expected: bool, name: str | None) -> None:
    assert goes_on(user, GONE, name=name) is expected


def test_another_name_of_a_file_that_is_gone() -> None:
    user = COUNT + "from app.t import other\n"

    assert goes_on(user, GONE)
    assert not goes_on(user, GONE, name="other")
    assert not goes_on(user, GONE, name=None)


@pytest.mark.parametrize(
    ("statement", "change", "expected"),
    [
        ("from app.t import count", None, False),
        ("from app.front import count", None, False),
        ("from app.t import count", GONE, True),
        ("import app.t", GONE, True),
        ("from app.front import count", GONE, True),
        # Python: cannot import name 't' from 'app'.
        ("from app import t", GONE, False),
    ],
)
def test_only_a_missing_module_is_caught(
    statement: str,
    change: Mapping[str, str | None] | None,
    expected: bool,
) -> None:
    user = guarded(statement, "except ModuleNotFoundError")

    assert goes_on(user, change) is expected
    assert goes_on(guarded(statement), change)


@pytest.mark.parametrize(
    ("front", "expected"),
    [
        ("from app.t import count", True),
        ("from app.t import *", True),
        ("from app.mid import count", True),
        # It gives the name all the same, or nobody can tell.
        (COUNT, False),
        ("from app.t import *\nfrom numpy import *", False),
        ("from app.t import *\ndef __getattr__(name): ...", False),
        ("from app.t import *\ndef count(): ...", False),
        ("from app.t import *\nfrom app.new import count", False),
    ],
)
def test_what_a_file_between_them_does(front: str, expected: bool) -> None:
    assert (
        goes_on(
            guarded("from app.front import count"),
            front=front + "\n",
            mid="from app.t import count\n",
            new="def count(): ...\n",
        )
        is expected
    )


def test_a_name_that_a_package_no_longer_passes_on() -> None:
    package = {"__init__": "from app.t import count\n"}
    change = {"app/__init__.py": ""}

    def left(user: str) -> bool:
        return goes_on(
            user,
            change,
            target="app/__init__.py",
            **package,
        )

    assert left(guarded("from app import count"))
    # The other way still works, but does not lead through the package.
    assert left(guarded("from app import count") + "from app.t import count\n")
    assert not left(guarded("from app import count") + "import app\n")
    assert not left(guarded("import app") + "app.count(1)\n")


def test_a_package_that_is_a_plain_folder_now() -> None:
    change = {"app/__init__.py": None}

    assert not goes_on(
        guarded("import app"),
        change,
        target="app/__init__.py",
        name=None,
    )


def test_relative_imports_and_imports_in_a_circle() -> None:
    circle = {"front": "from .mid import *\n", "mid": "from .front import *\n"}

    assert goes_on(guarded("from .t import count"))
    assert not goes_on(guarded("from . import t"))
    assert goes_on(guarded("from . import t"), GONE)
    assert goes_on(COUNT + "from .front import count\n", **circle)


def test_a_file_that_was_not_read_in_full() -> None:
    before = {"app/t.py": T, "app/user.py": COUNT}
    old = version(before)
    paths = [*before]

    assert not Guards(
        old,
        Version(paths, lambda path: old.read(path) if "user" in path else None),
    ).goes_on_without("app/user.py", "app/t.py", "count")


def test_the_commit_hook_can_load_it() -> None:
    code = (
        "import sys, app.graph.guards\n"
        "heavy = {'pydantic', 'pathspec', 'tree_sitter'}\n"
        "print(sorted(heavy & set(sys.modules)))\n"
    )
    result = subprocess.run(
        [sys.executable, "-c", code],
        cwd=BACKEND,
        capture_output=True,
        text=True,
        check=True,
    )

    assert result.stdout.strip() == "[]"


@pytest.mark.parametrize("line", ["from app.m{} import *", "from app.m{} import count"])
@pytest.mark.parametrize("change", [None, GONE])
def test_a_very_long_chain_of_files(
    line: str,
    change: Mapping[str, str | None] | None,
) -> None:
    chain = {f"m{n}": line.format(n + 1) + "\n" for n in range(3000)}
    chain["m3000"] = "from app.t import count\n"

    assert goes_on(guarded("from app.m0 import count"), change, **chain)
    assert not goes_on(COUNT + "from app.m0 import count as c\n", change, **chain)
    assert not goes_on(COUNT + "import app.m0\n", change, **chain)


@pytest.mark.parametrize(
    "top",
    [
        "from app.a import *\nfrom app.b import *\n",
        "from app.a import count\nfrom app.b import count\n",
        "from app.a import *\nfrom app.t import *\n",
    ],
)
@pytest.mark.parametrize("change", [None, GONE])
def test_two_ways_to_one_file(
    top: str,
    change: Mapping[str, str | None] | None,
) -> None:
    files = {
        "top": top,
        "a": "from app.t import *\n",
        "b": "from app.t import *\n",
    }

    assert goes_on(guarded("from app.top import count"), change, **files)


def test_many_ways_and_circles_take_no_time() -> None:
    """Each file has all from every other one."""

    names = [f"m{n}" for n in range(40)]
    files = {
        name: "".join(f"from app.{other} import *\n" for other in names)
        for name in names
    }
    files["m0"] += "from app.t import *\n"

    assert not goes_on(guarded("from app.m39 import count"), **files)


def test_a_circle_does_not_change_what_is_asked_later() -> None:
    files = {
        "a": "from app.b import count\nfrom app.gone import *\n",
        "b": "from app.a import *\nfrom app.t import *\n",
        "gone": "x = 1\n",
    }
    before = {
        "app/t.py": T,
        **{f"app/{path}.py": text for path, text in files.items()},
        "app/u.py": guarded("from app.a import count"),
        "app/v.py": guarded("from app.b import count"),
    }
    now = {**before, "app/t.py": NO_COUNT, "app/gone.py": None}
    answers = []

    for order in (["app/u.py", "app/v.py"], ["app/v.py", "app/u.py"]):
        guards = Guards(version(before), version(now))
        answers.append(
            {
                path: guards.goes_on_without(path, "app/t.py", "count")
                for path in order
            },
        )

    assert answers[0] == answers[1] == {"app/u.py": True, "app/v.py": True}


def test_thousands_of_guarded_imports_take_no_time() -> None:
    names = [f"n{number}" for number in range(2_000)]
    before = {
        "app/__init__.py": "",
        "app/t.py": "".join(f"{name} = 1\n" for name in names),
        "app/user.py": "".join(guarded(f"from app.t import {name}") for name in names),
    }
    guards = Guards(version(before), version({**before, "app/t.py": ""}))
    started = time.perf_counter()

    assert all(guards.goes_on_without("app/user.py", "app/t.py", name) for name in names)
    assert time.perf_counter() - started < 5


def test_a_module_loaded_by_a_call_leads_to_itself_only() -> None:
    files = {"__init__": "from app.t import count\n", "b": "x = 1\n"}
    user = guarded("from app import count") + "import importlib\n"

    assert goes_on(user + 'importlib.import_module("app.b")\n', **files)
    assert not goes_on(user + 'importlib.import_module("app")\n', **files)
