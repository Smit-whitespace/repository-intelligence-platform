"""Tests for following Python imports to files of the project."""

import textwrap
import time
from collections.abc import Iterable, Mapping

import pytest

from app.graph.python_reader import read_python
from app.graph.resolver import (
    ImportEdge,
    NotFollowed,
    Resolved,
    Resolver,
)
from app.graph.syntax import FileSyntax


class Project:
    """A made-up tree that records which files the resolver reads."""

    def __init__(
        self,
        files: Mapping[str, str] | Iterable[str],
        unreadable: Iterable[str] = (),
    ) -> None:
        self.files = (
            dict(files)
            if isinstance(files, Mapping)
            else dict.fromkeys(files, "")
        )
        self.unreadable = set(unreadable)
        self.reads: list[str] = []
        self.resolver = Resolver(
            self.files,
            self.read,
        )

    def read(self, path: str) -> FileSyntax | None:
        self.reads.append(path)

        if path in self.unreadable:
            return None

        return read_python(path, textwrap.dedent(self.files[path]))

    def resolve(self, path: str, source: str) -> Resolved:
        return self.resolver.resolve(
            read_python(path, textwrap.dedent(source).lstrip("\n")),
        )

    def targets(self, path: str, source: str) -> list[str]:
        """The targets of an import that must be followed completely."""

        resolved = self.resolve(path, source)

        assert resolved.not_followed == ()

        return [edge.target for edge in resolved.edges]


NOTHING = Resolved(edges=(), not_followed=())


# Where an absolute import is looked for


def test_from_import_of_a_name_in_a_module() -> None:
    project = Project(["app/models.py", "app/main.py"])

    resolved = project.resolve(
        "app/main.py",
        """
        from app.models import (
            Chat,
            Message as M,
        )
        """,
    )

    assert resolved == Resolved(
        edges=(
            ImportEdge("app/main.py", "app/models.py", "Chat", 2, 4),
            ImportEdge("app/main.py", "app/models.py", "Message", 3, 4),
        ),
        not_followed=(),
    )
    assert project.reads == []


def test_whole_module_import_has_no_name() -> None:
    project = Project(["app/models.py", "main.py"])

    resolved = project.resolve("main.py", "import app.models as m\n")

    assert resolved.edges == (
        ImportEdge("main.py", "app/models.py", None, 1, 1),
    )


def test_repository_root_is_tried_before_deeper_folders() -> None:
    project = Project(
        ["lib/x.py", "backend/lib/x.py", "backend/app/lib/x.py"],
    )

    assert project.targets("backend/app/m.py", "import lib.x") == ["lib/x.py"]


def test_shallower_folder_is_tried_before_deeper_one() -> None:
    project = Project(["backend/lib/x.py", "backend/app/lib/x.py"])

    assert project.targets("backend/app/m.py", "import lib.x") == [
        "backend/lib/x.py",
    ]


def test_module_beside_the_importing_file() -> None:
    project = Project(["scripts/helper.py", "scripts/run.py"])

    assert project.targets("scripts/run.py", "import helper") == [
        "scripts/helper.py",
    ]


def test_a_package_folder_is_not_searched() -> None:
    files = ["adapters/redis.py", "adapters/base.py"]
    source = "import redis\nfrom redis import Redis\nfrom redis.asyncio import X"

    # Neither an edge nor "not followed": it is the installed package.
    assert Project([*files, "adapters/__init__.py"]).resolve(
        "adapters/base.py",
        source,
    ) == NOTHING

    # Without __init__.py nothing tells the two apart.
    assert Project(files).targets("adapters/base.py", "import redis") == [
        "adapters/redis.py",
    ]


def test_folders_above_a_package_are_searched() -> None:
    project = Project(
        [
            "src/shop/__init__.py",
            "src/shop/db/__init__.py",
            "src/shop/db/redis.py",
            "src/shop/redis.py",
            "src/tools.py",
        ],
    )

    assert project.targets(
        "src/shop/db/base.py",
        "import redis\nimport tools\nfrom shop.db import redis\n",
    ) == ["src/tools.py", "src/shop/db/redis.py"]


@pytest.mark.parametrize(
    ("init", "expected"),
    [
        ([], ["tests/helpers.py", "tests/helpers.py"]),
        (["tests/__init__.py"], ["tests/helpers.py"]),
    ],
)
def test_tests_folder_with_and_without_init(
    init: list[str],
    expected: list[str],
) -> None:
    project = Project(["tests/helpers.py", "tests/test_a.py", *init])

    assert project.targets(
        "tests/test_a.py",
        "from tests.helpers import x\nfrom helpers import x",
    ) == expected


def test_a_project_folder_is_searched_even_if_it_is_a_package() -> None:
    project = Project(
        ["lib/pyproject.toml", "lib/__init__.py", "lib/text.py"],
    )

    assert project.targets("lib/m.py", "import text") == ["lib/text.py"]


def test_a_folder_that_lacks_the_module_does_not_end_the_search() -> None:
    project = Project(["app/other.py", "backend/app/chat.py"])

    assert project.targets(
        "backend/tests/t.py",
        "from app.chat import x\nfrom app import chat",
    ) == ["backend/app/chat.py", "backend/app/chat.py"]


def test_a_module_in_an_earlier_folder_hides_a_later_package() -> None:
    project = Project(["app.py", "backend/app/chat.py"])

    assert project.targets("backend/m.py", "from app import chat") == [
        "app.py",
    ]


@pytest.mark.parametrize("marker", ["pyproject.toml", "setup.py"])
def test_src_layout_with_tests_beside_it(marker: str) -> None:
    project = Project([marker, "src/pkg/core.py", "tests/test_core.py"])

    assert project.targets(
        "tests/test_core.py",
        "from pkg.core import run",
    ) == ["src/pkg/core.py"]


def test_folder_with_a_project_file_is_a_source_root() -> None:
    project = Project(
        ["libs/util/pyproject.toml", "libs/util/util/text.py", "web/m.py"],
    )

    assert project.targets("web/m.py", "import util.text") == [
        "libs/util/util/text.py",
    ]


def test_src_without_a_project_file_is_not_a_source_root() -> None:
    project = Project(["src/pkg/core.py", "tests/t.py"])

    assert project.resolve("tests/t.py", "import pkg.core") == NOTHING


def test_own_project_is_tried_before_the_others() -> None:
    project = Project(
        [
            "one/pyproject.toml",
            "one/src/app/x.py",
            "two/pyproject.toml",
            "two/src/app/x.py",
        ],
    )

    assert project.targets("two/tests/t.py", "import app.x") == [
        "two/src/app/x.py",
    ]


def test_a_package_ends_the_search() -> None:
    project = Project(
        [
            "one/pyproject.toml",
            "one/app/__init__.py",
            "one/app/m.py",
            "two/pyproject.toml",
            "two/app/__init__.py",
            "two/app/version.py",
        ],
    )

    assert project.resolve("one/app/m.py", "from app.version import X") == (
        Resolved(
            (),
            (NotFollowed("one/app/m.py", 1, "from app.version import X"),),
        )
    )


@pytest.mark.parametrize("own", ["one/app/db.py", "one/app/db/__init__.py"])
def test_a_package_further_down_ends_the_search_too(own: str) -> None:
    project = Project(
        ["one/setup.py", own, "two/setup.py", "two/app/db/version.py"],
    )

    resolved = project.resolve("one/m.py", "import app.db.version")

    assert resolved.edges == ()
    assert len(resolved.not_followed) == 1


def test_a_nested_project_comes_before_the_repository_root() -> None:
    project = Project(
        [
            "pyproject.toml",
            "app/__init__.py",
            "app/db.py",
            "svc/pyproject.toml",
            "svc/app/__init__.py",
            "svc/app/db.py",
        ],
    )

    for path in ("svc/app/m.py", "svc/tests/t.py"):
        assert project.targets(path, "import app.db") == ["svc/app/db.py"]


def test_the_repository_root_is_searched_even_with_an_init_file() -> None:
    project = Project(["__init__.py", "app/x.py", "svc/setup.py"])

    for path in ("app/m.py", "svc/m.py"):
        assert project.targets(path, "import app.x") == ["app/x.py"]


def test_folders_between_the_root_and_the_project() -> None:
    project = Project(["libs/shared/x.py", "libs/svc/setup.py"])

    assert project.targets("libs/svc/m.py", "import shared.x") == [
        "libs/shared/x.py",
    ]


def test_a_single_file_of_another_project_is_not_reached() -> None:
    project = Project(
        [
            "one/pyproject.toml",
            "two/pyproject.toml",
            "two/yaml.py",
            "two/src/toml.py",
            "two/src/shop/cart.py",
        ],
    )

    assert project.resolve("one/m.py", "import yaml, toml") == NOTHING
    assert project.targets("one/m.py", "import shop.cart") == [
        "two/src/shop/cart.py",
    ]


def test_a_folder_shared_by_two_projects() -> None:
    project = Project(
        [
            "one/setup.py",
            "one/acme/a.py",
            "two/setup.py",
            "two/acme/b.py",
        ],
    )

    assert project.targets(
        "one/m.py",
        "from acme import a\nfrom acme import b\nimport acme.b",
    ) == ["one/acme/a.py", "two/acme/b.py", "two/acme/b.py"]


def test_the_own_project_is_not_searched_a_second_time() -> None:
    # From a/m.py, ``a.a`` is the module a/a/a.py, so it has no submodule.
    project = Project(["setup.py", "a/m.py", "a/a/a.py"])

    assert project.resolve("a/m.py", "import a.a.a").edges == ()


def test_a_package_further_on_wins_over_a_bare_folder() -> None:
    project = Project(
        {
            "setup.py": "",
            "shop/cart.py": "",
            "src/shop/__init__.py": "",
            "src/shop/cart.py": "",
        },
    )

    assert project.targets("m.py", "import shop\nimport shop.cart") == [
        "src/shop/__init__.py",
        "src/shop/cart.py",
    ]


# What a dotted name is


def test_package_is_its_init_file() -> None:
    project = Project(["app/chat/__init__.py"])

    assert project.targets("m.py", "import app.chat") == [
        "app/chat/__init__.py",
    ]


def test_package_wins_over_module_of_the_same_name_as_in_python() -> None:
    project = Project(["app/chat.py", "app/chat/__init__.py"])

    assert project.targets("m.py", "import app.chat") == [
        "app/chat/__init__.py",
    ]


def test_folder_without_init_has_only_its_submodules_as_targets() -> None:
    project = Project(["app/chat/models.py"])

    assert project.resolve("m.py", "import app.chat") == NOTHING
    assert project.resolve("m.py", "from app import chat") == NOTHING
    assert project.targets("m.py", "from app.chat import models") == [
        "app/chat/models.py",
    ]


def test_submodule_is_meant_if_the_package_does_not_bind_the_name() -> None:
    project = Project(["app/__init__.py", "app/chat.py"])

    assert project.targets("m.py", "from app import chat") == ["app/chat.py"]
    assert project.reads == ["app/__init__.py"]


@pytest.mark.parametrize(
    ("init", "expected"),
    [
        ("from .settings import config", ["a/__init__.py", "a/settings.py"]),
        ("from .settings import *", ["a/__init__.py", "a/settings.py"]),
        ("config = 1", ["a/__init__.py"]),
        ("from . import config", ["a/__init__.py", "a/config.py"]),
        ("from .config import config", ["a/__init__.py", "a/config.py"]),
        ("from .config import other", ["a/config.py"]),
    ],
)
def test_name_bound_by_the_package_wins_over_its_submodule(
    init: str,
    expected: list[str],
) -> None:
    project = Project(
        {
            "a/__init__.py": init,
            "a/config.py": "",
            "a/settings.py": "config = 1",
        },
    )

    assert project.targets("m.py", "from a import config") == expected


def test_package_that_imports_its_own_submodule() -> None:
    project = Project({"a/__init__.py": "from . import b", "a/b.py": ""})

    assert project.targets("a/__init__.py", "from . import b") == ["a/b.py"]


def test_module_beside_a_folder_of_the_same_name() -> None:
    project = Project(["a.py", "a/b.py"])

    assert project.targets("m.py", "import a\nfrom a import b") == [
        "a.py",
        "a.py",
    ]
    assert project.resolve("m.py", "from a.b import x") == Resolved(
        (),
        (NotFollowed("m.py", 1, "from a.b import x"),),
    )


def test_star_import_reaches_the_file_of_the_module() -> None:
    project = Project(["app/models.py"])

    assert project.resolve("m.py", "from app.models import *").edges == (
        ImportEdge("m.py", "app/models.py", "*", 1, 1),
    )


# This repository's layout: no __init__.py above app/chat, and the only
# pyproject.toml at the root.


def test_this_repositorys_layout() -> None:
    project = Project(
        {
            "pyproject.toml": "",
            "backend/app/main.py": "",
            "backend/app/chat/models.py": "",
            "backend/app/llm/__init__.py": "",
            "backend/app/llm/httpx.py": "",
            "backend/app/indexing/__init__.py": "from .indexer import Indexer",
            "backend/app/indexing/indexer.py": "",
            "backend/eval/run.py": "",
            "backend/tests/__init__.py": "",
            "backend/tests/chat/__init__.py": "",
            "backend/tests/chat/test_models.py": "",
        },
    )

    source = """
        from app.chat.models import Chat
        from app.indexing import Indexer
        from eval import run
        """

    for path in (
        "backend/tests/chat/test_models.py",
        "backend/app/chat/service.py",
        "backend/eval/other.py",
    ):
        assert project.targets(path, source) == [
            "backend/app/chat/models.py",
            "backend/app/indexing/__init__.py",
            "backend/app/indexing/indexer.py",
            "backend/eval/run.py",
        ]

    assert project.resolve("backend/app/llm/client.py", "import httpx") == (
        NOTHING
    )


# Outside the project


def test_standard_library_name_is_outside_even_beside_such_a_file() -> None:
    project = Project(["app/types.py", "types.py"])

    assert project.resolve(
        "app/m.py",
        "import types\nfrom types import ModuleType\ntypes.ModuleType",
    ) == NOTHING
    assert project.targets("app/m.py", "from .types import X") == [
        "app/types.py",
    ]


def test_installed_package_is_outside() -> None:
    project = Project(["app/m.py"])

    assert project.resolve(
        "app/m.py",
        "import numpy.linalg as la\nfrom httpx import Client\nla.norm",
    ) == NOTHING


def test_file_named_like_the_package_it_wraps() -> None:
    project = Project(["llm/ollama.py", "llm/base.py"])

    assert project.resolve(
        "llm/ollama.py",
        """
        import ollama
        from ollama import Client
        from ollama.types import Message

        ollama.chat
        """,
    ) == NOTHING


# Relative imports


def test_relative_imports() -> None:
    project = Project(
        ["a/b/c.py", "a/b/d.py", "a/e.py", "a/b/__init__.py", "a/f/g.py"],
    )

    assert project.targets(
        "a/b/c.py",
        """
        from . import d
        from .d import x
        from .. import e
        from ..f.g import y
        """,
    ) == ["a/b/d.py", "a/b/d.py", "a/e.py", "a/f/g.py"]


def test_one_dot_in_an_init_file_is_its_own_folder() -> None:
    project = Project(["a/__init__.py", "a/b.py", "b.py"])

    assert project.targets("a/__init__.py", "from .b import x") == ["a/b.py"]


def test_relative_import_is_not_looked_for_elsewhere() -> None:
    project = Project(["a/m.py", "x.py"])

    resolved = project.resolve("a/m.py", "from .x import y")

    assert resolved.edges == ()
    assert len(resolved.not_followed) == 1


# Not followed


@pytest.mark.parametrize(
    "source",
    [
        "from .missing import x",
        "from . import missing",
        "from ... import above_the_root",
        "from ....far.away import x as y",
        "import app.gone",
        "import app.gone as g",
        "from app.gone import x",
        "from app import gone",
        "from app.gone import *",
        "from app.chat.inner import x",
    ],
)
def test_import_of_the_project_that_is_missing(source: str) -> None:
    project = Project(["app/chat.py", "app/m.py"])

    assert project.resolve("app/m.py", f"\n\n{source}") == Resolved(
        edges=(),
        not_followed=(NotFollowed("app/m.py", 1, source),),
    )


def test_missing_submodule_imported_by_its_own_package() -> None:
    project = Project(["a/__init__.py"])

    assert project.resolve("a/__init__.py", "from . import _native") == (
        Resolved((), (NotFollowed("a/__init__.py", 1, "from . import _native"),))
    )


def test_not_followed_once_and_in_order() -> None:
    project = Project(["a/m.py"])

    resolved = project.resolve(
        "a/m.py",
        "from .b import x, x\nfrom .a import y",
    )

    assert [(item.line, item.what) for item in resolved.not_followed] == [
        (1, "from .b import x"),
        (2, "from .a import y"),
    ]


# Names passed on by __init__.py


def test_name_passed_on_gives_both_edges() -> None:
    project = Project(
        {"a/__init__.py": "from .impl import b", "a/impl.py": ""},
    )

    assert project.resolve("m.py", "from a import (\n  b as c)").edges == (
        ImportEdge("m.py", "a/__init__.py", "b", 2, 2),
        ImportEdge("m.py", "a/impl.py", "b", 2, 2),
    )


def test_name_followed_through_renames_and_packages() -> None:
    project = Project(
        {
            "a/__init__.py": "from a.x import Two as One",
            "a/x/__init__.py": "from .impl import Three as Two",
            "a/x/impl.py": "from elsewhere import Three",
            "elsewhere.py": "",
        },
    )

    # The file between them is reached by a/__init__.py, not by m.py.
    assert project.targets("m.py", "from a import One") == [
        "a/__init__.py",
        "a/x/impl.py",
    ]


def test_module_passed_on() -> None:
    project = Project(
        {"a/__init__.py": "import lib.text as text", "lib/text.py": ""},
    )

    assert project.targets("m.py", "from a import text") == [
        "a/__init__.py",
        "lib/text.py",
    ]


def test_both_sides_of_a_fallback_are_followed() -> None:
    project = Project(
        {
            "a/__init__.py": """
                try:
                    from .fast import run
                except ImportError:
                    from .slow import run
                """,
            "a/fast.py": "",
            "a/slow.py": "",
        },
    )

    assert project.targets("m.py", "from a import run") == [
        "a/__init__.py",
        "a/fast.py",
        "a/slow.py",
    ]


@pytest.mark.parametrize(
    "init",
    [
        "def b(): ...",
        "from numpy import b",
        "from .gone import b",
        "from .impl import other",
        "",
    ],
)
def test_name_that_leads_no_further_than_the_init_file(init: str) -> None:
    project = Project({"a/__init__.py": init, "a/impl.py": ""})

    assert project.targets("m.py", "from a import b") == ["a/__init__.py"]


def test_name_passed_on_by_an_ordinary_file_is_not_followed() -> None:
    project = Project({"a.py": "from b import x", "b.py": ""})

    assert project.targets("m.py", "from a import x") == ["a.py"]
    assert project.reads == []


def test_circular_reexport_ends() -> None:
    project = Project(
        {
            "a/__init__.py": "from b import x",
            "b/__init__.py": "from a import x",
        },
    )

    assert project.targets("m.py", "from a import x") == ["a/__init__.py"]


def test_circular_star_import_ends() -> None:
    project = Project(
        {"a/__init__.py": "from b import *", "b/__init__.py": "from a import *"},
    )

    assert project.targets("m.py", "from a import x") == ["a/__init__.py"]


def test_reexport_is_followed_for_at_most_eight_steps() -> None:
    files = {
        f"p{step}/__init__.py": f"from p{step + 1} import x"
        for step in range(12)
    }

    assert Project(files).targets("m.py", "from p0 import x") == [
        "p0/__init__.py",
        "p8/__init__.py",
    ]


def test_unreadable_init_file_still_gets_an_edge() -> None:
    project = Project(["a/__init__.py"], unreadable=["a/__init__.py"])

    assert project.targets("m.py", "from a import x") == ["a/__init__.py"]


def test_unreadable_init_file_further_on_ends_the_chain() -> None:
    project = Project(
        {"a/__init__.py": "from .b import x", "a/b/__init__.py": ""},
        unreadable=["a/b/__init__.py"],
    )

    assert project.targets("m.py", "from a import x") == [
        "a/__init__.py",
        "a/b/__init__.py",
    ]


def test_name_passed_on_by_a_star_import() -> None:
    project = Project(
        {
            "a/__init__.py": """
                from .one import *
                from .sub import *
                """,
            "a/one.py": "def other(): ...",
            "a/sub/__init__.py": "from .two import *",
            "a/sub/two.py": "def x(): ...\ndef _hidden(): ...",
        },
    )

    assert project.targets("m.py", "from a import x") == [
        "a/__init__.py",
        "a/sub/two.py",
    ]
    assert project.targets("m.py", "from a import other") == [
        "a/__init__.py",
        "a/one.py",
    ]
    assert project.targets("m.py", "from a import _hidden, unknown") == [
        "a/__init__.py",
        "a/__init__.py",
    ]


def test_each_file_is_read_at_most_once() -> None:
    project = Project(
        {
            "a/__init__.py": "from .b import x, y",
            "a/b.py": "",
            "c/__init__.py": "",
        },
        unreadable=["c/__init__.py"],
    )

    for path in ("m.py", "n.py"):
        project.resolve(path, "from a import x, y\nfrom c import z, w")

    assert project.reads == ["a/__init__.py", "c/__init__.py"]


# Dotted uses of an imported module


def test_dotted_use_reaches_the_deepest_file() -> None:
    project = Project(["app/indexing/indexer.py", "app/indexing/__init__.py"])

    assert project.resolve(
        "m.py",
        """
        from app import indexing

        indexing.indexer.X.build
        run(indexing.indexer)
        """,
    ).edges == (
        ImportEdge("m.py", "app/indexing/__init__.py", "indexing", 1, 1),
        ImportEdge("m.py", "app/indexing/indexer.py", "X", 3, 3),
        ImportEdge("m.py", "app/indexing/indexer.py", None, 4, 4),
    )


@pytest.mark.parametrize(
    ("statement", "use"),
    [
        ("import app", "app.a.b.X"),
        ("import app.other", "app.a.b.X"),
        ("import app.a as q", "q.b.X"),
        ("from app import a as q", "q.b.X"),
        ("from . import a", "a.b.X"),
    ],
)
def test_dotted_use_of_every_kind_of_import(statement: str, use: str) -> None:
    project = Project(["app/a/b.py", "app/other.py"])

    resolved = project.resolve("app/m.py", f"{statement}\n{use}")

    assert resolved.edges[-1] == ImportEdge("app/m.py", "app/a/b.py", "X", 2, 2)


def test_dotted_use_of_a_name_passed_on() -> None:
    project = Project(
        {"app/__init__.py": "from .impl import Run", "app/impl.py": ""},
    )

    assert project.resolve("m.py", "import app\n\napp.Run()").edges == (
        ImportEdge("m.py", "app/__init__.py", None, 1, 1),
        ImportEdge("m.py", "app/impl.py", "Run", 3, 3),
    )


@pytest.mark.parametrize(
    "package",
    [{}, {"lib/pkg/__init__.py": ""}],
)
@pytest.mark.parametrize(
    "source",
    ["import a\na.pkg.d.X", "from a import pkg\npkg.d.X"],
)
def test_dotted_use_through_a_module_passed_on(
    package: dict[str, str],
    source: str,
) -> None:
    project = Project(
        {"a/__init__.py": "from lib import pkg", "lib/pkg/d.py": "", **package},
    )

    assert project.resolve("m.py", source).edges[-1] == ImportEdge(
        "m.py",
        "lib/pkg/d.py",
        "X",
        2,
        2,
    )


def test_dotted_use_of_a_name_passed_on_by_a_module_passed_on() -> None:
    project = Project(
        {
            "a/__init__.py": "from lib import pkg",
            "lib/pkg/__init__.py": "from .impl import X",
            "lib/pkg/impl.py": "",
        },
    )

    for source in ("import a\na.pkg.X", "from a import pkg\npkg.X"):
        assert (
            ImportEdge("m.py", "lib/pkg/impl.py", "X", 2, 2)
            in project.resolve("m.py", source).edges
        )


def test_dotted_use_of_the_submodule_that_was_imported() -> None:
    project = Project(
        {
            "a/__init__.py": "from .other import b",
            "a/other.py": "",
            "a/b/__init__.py": "from .impl import X",
            "a/b/impl.py": "",
        },
    )

    # Importing a.b makes it the ``b`` of ``a``, whatever a/__init__.py did.
    assert project.targets("m.py", "import a.b\na.b.X") == [
        "a/b/__init__.py",
        "a/b/impl.py",
    ]


def test_use_that_only_repeats_the_import_gives_no_second_edge() -> None:
    project = Project(["app/models.py"])

    resolved = project.resolve(
        "m.py",
        """
        import app.models
        from app import models

        app.models.X
        models.Y
        """,
    )

    assert [edge.line for edge in resolved.edges] == [1, 2]


def test_use_of_a_class_or_attribute_gives_no_edge() -> None:
    project = Project(["app/models.py", "app/sub/thing.py"])

    assert project.resolve(
        "m.py",
        """
        from app.models import Chat
        import app.sub

        Chat.create.x
        app.sub.nothing
        """,
    ) == Resolved(
        edges=(ImportEdge("m.py", "app/models.py", "Chat", 1, 1),),
        not_followed=(),
    )


# Order and repeats


def test_edges_come_once_ordered_by_line_then_target() -> None:
    project = Project(["b.py", "a.py", "c.py"])

    assert project.resolve(
        "m.py",
        "import c\nimport b, a, b\n",
    ).edges == (
        ImportEdge("m.py", "c.py", None, 1, 1),
        ImportEdge("m.py", "a.py", None, 2, 2),
        ImportEdge("m.py", "b.py", None, 2, 2),
    )


def test_import_module_with_a_fixed_string() -> None:
    project = Project(["app/x.py"])

    assert project.targets(
        "m.py",
        'import importlib\nimportlib.import_module("app.x")',
    ) == ["app/x.py"]


def test_a_file_that_imports_itself_gives_nothing() -> None:
    project = Project(["app/x.py"])

    assert project.resolve("app/x.py", "import app.x\napp.x.y") == NOTHING


@pytest.mark.parametrize("count", [7, 9, 12])
def test_star_imports_too_long_to_follow_give_no_other_file(
    count: int,
) -> None:
    files = {
        f"p{number}/__init__.py": f"from p{number + 1} import *"
        for number in range(count)
    }
    files[f"p{count}/__init__.py"] = "def f(): ..."

    # The package that is named, and the end if it is reached.
    reached = [0, count] if count < 8 else [0]

    assert Project(files).targets("main.py", "from p0 import f") == [
        f"p{number}/__init__.py" for number in reached
    ]


def test_the_last_star_import_may_lead_to_an_ordinary_file() -> None:
    files = {
        f"p{number}/__init__.py": f"from p{number + 1} import *"
        for number in range(8)
    }

    assert Project({**files, "p8.py": "def f(): ..."}).targets(
        "main.py",
        "from p0 import f",
    ) == ["p0/__init__.py", "p8.py"]


def test_a_name_bound_twice_does_not_double_the_work() -> None:
    depth = 18
    files = {
        "/".join(["a"] * count + ["__init__.py"]): (
            "from . import a\nfrom . import a\n"
        )
        for count in range(1, depth)
    }
    last = "/".join(["a"] * depth + ["__init__.py"])
    files[last] = "x = 1"
    project = Project(files)
    start = time.monotonic()
    resolved = project.resolve(
        "main.py",
        "import a\n" + ".".join(["a"] * depth) + ".x\n",
    )

    assert time.monotonic() - start < 0.5
    assert [edge.target for edge in resolved.edges] == ["a/__init__.py", last]


@pytest.mark.parametrize(
    "call",
    [
        'importlib.import_module("config.settings")',
        '__import__("config.settings")',
    ],
)
def test_a_module_loaded_by_a_call_gives_the_file_no_name(call: str) -> None:
    files = {
        "config/__init__.py": "",
        "config/settings.py": "",
        "config/other.py": "",
        "app/__init__.py": "",
        "app/config/__init__.py": "",
        "app/config/other.py": "",
        "app/user.py": (
            f"import importlib\nfrom app import config\n{call}\nconfig.other.x\n"
        ),
    }

    resolved = Project(files).resolve("app/user.py", files["app/user.py"])

    assert [(edge.target, edge.line) for edge in resolved.edges] == [
        ("app/config/__init__.py", 2),
        # The module itself is imported.
        ("config/settings.py", 3),
        ("app/config/other.py", 4),
    ]
