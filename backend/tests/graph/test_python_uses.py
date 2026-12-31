"""Tests for finding who uses a Python definition."""

import textwrap
from functools import lru_cache
from pathlib import Path

import pytest

from app.graph.snapshot import Readings, Snapshot, Use, build_snapshot

BACKEND = Path(__file__).parents[2]


def graph(files: dict[str, str]) -> Snapshot:
    return build_snapshot(
        {
            path: textwrap.dedent(text).lstrip("\n")
            for path, text in files.items()
        },
        Readings(),
    )


def places(
    snapshot: Snapshot,
    path: str,
    name: str,
) -> list[tuple[str, int, str]]:
    return [
        (use.path, use.line, use.kind)
        for use in snapshot.uses_of((path, name))
    ]


SERVICE = """
class Config:
    def check(self) -> "Config": ...

class Service:
    config: Config

    def __init__(self, size: int = 1) -> None: ...

    def chat(self, text: str) -> "Service": ...

    @property
    def parent(self) -> "Service": ...

    @classmethod
    def make(cls) -> "Service": ...

    @staticmethod
    def helper() -> Config: ...

class Other:
    def chat(self) -> None: ...

def build() -> Service: ...

def find() -> Service | None: ...

async def load() -> Service: ...
"""


def chat_lines(source: str, name: str = "Service.chat") -> list[int]:
    """Lines of main.py that use ``name`` of service.py."""

    snapshot = graph({"service.py": SERVICE, "main.py": source})

    assert snapshot.partly_read == ()

    return [
        use.line
        for use in snapshot.uses_of(("service.py", name))
        if use.path == "main.py" and use.kind != "import"
    ]


# Names follow Python's scopes


@pytest.mark.parametrize(
    "source",
    [
        "def f(build): return build()",
        "def f(*build): return build()",
        "def f(**build): return build()",
        "def f(*, build): return build()",
        "def f():\n    build = 1\n    return build",
        "def f():\n    build += 1",
        "def f(xs): return [build for build in xs]",
        "def f(xs): return {build: 1 for build in xs}",
        "def f(xs): return list(build for _, build in xs)",
        "def f():\n    try: pass\n    except OSError as build: print(build)",
        "def f():\n    with open('x') as build: print(build)",
        "def f(x):\n    match x:\n        case build: print(build)",
        "def f(x):\n    match x:\n        case [*build]: print(build)",
        "def f(x):\n    match x:\n        case {**build}: print(build)",
        "f = lambda build: build()",
        "def f():\n    def build(): ...\n    build()",
        "def f():\n    class build: ...\n    build()",
        "def f():\n    import build\n    build()",
        "def f():\n    for build in (): print(build)",
        "def f(xs):\n    if (build := xs): print(build)",
        "def f(xs):\n    [build := x for x in xs]\n    print(build)",
        "def f():\n    build = 1\n    def g(): return build",
        "def f[build](x: build) -> build: ...",
        "class C[build]:\n    x: build",
        "class C:\n    build = 1\n    x = build",
    ],
)
def test_a_name_that_means_something_else_is_not_a_use(source: str) -> None:
    assert chat_lines(f"from service import build\n{source}\n", "build") == []


@pytest.mark.parametrize(
    ("source", "line"),
    [
        ("def f(x=build()): ...", 2),
        ("def f(build=build): ...", 2),
        ("def f(xs): return [x for x in build()]", 2),
        ("def f(build): ...\nbuild()", 3),
        ("class C:\n    build = 1\n    def f(self): return build()", 4),
        ("def f():\n    global build\n    return build", 4),
        ("def f():\n    [build for build in ()]\n    build()", 4),
        ("f = lambda x: build()", 2),
        ("def f():\n    def g(build): ...\n    build()", 4),
        ("@build\ndef f(): ...", 2),
        ("x = f'{build()}'", 2),
    ],
)
def test_a_name_that_means_the_import_is_a_use(
    source: str,
    line: int,
) -> None:
    source = f"from service import build\n{source}\n"

    assert chat_lines(source, "build") == [line]


def test_nonlocal_means_the_enclosing_function() -> None:
    source = """
    from service import Other, Service

    def outer():
        item = Service()

        def inner():
            nonlocal item
            item.chat()
    """

    assert chat_lines(source) == [8]
    assert chat_lines(source.replace("item.chat", "item = Other(); item.chat")) == []


def test_a_name_is_used_where_it_is_written() -> None:
    snapshot = graph(
        {
            "service.py": SERVICE,
            "main.py": """
            from service import (
                Service,
                build,
            )

            class Runner(Service):
                def run(self, other: Service) -> None:
                    build(
                        1,
                    )
                    print(build)
            """,
        },
    )

    assert snapshot.uses_of(("service.py", "build")) == (
        Use(("service.py", "build"), "main.py", 3, 3, "", "import"),
        Use(("service.py", "build"), "main.py", 8, 10, "Runner.run", "call"),
        Use(("service.py", "build"), "main.py", 11, 11, "Runner.run", "name"),
    )
    assert [
        use
        for use in snapshot.uses_of(("service.py", "Service"))
        if use.path == "main.py"
    ] == [
        Use(("service.py", "Service"), "main.py", 2, 2, "", "import"),
        Use(("service.py", "Service"), "main.py", 6, 6, "Runner", "base"),
        Use(("service.py", "Service"), "main.py", 7, 7, "Runner.run", "type"),
    ]
    assert [
        (use.line, use.target[1], use.kind)
        for use in snapshot.uses_in("main.py")
    ] == [
        (2, "Service", "import"),
        (3, "build", "import"),
        (6, "Service", "base"),
        (7, "Service", "type"),
        (8, "build", "call"),
        (11, "build", "name"),
    ]


def test_the_line_of_a_method_is_where_its_name_is() -> None:
    snapshot = graph(
        {
            "service.py": SERVICE,
            "main.py": """
            from service import Service

            def f(service: Service):
                (
                    service
                    .chat(
                        "x",
                    )
                )
            """,
        },
    )

    (use,) = snapshot.uses_of(("service.py", "Service.chat"))

    assert (use.line, use.end_line, use.inside) == (6, 8, "f")


def test_inside_a_nested_function_is_the_definition_around_it() -> None:
    snapshot = graph(
        {
            "service.py": SERVICE,
            "main.py": """
            from service import build

            class C:
                def f(self):
                    def g():
                        class D:
                            def h(self): build()
            """,
        },
    )

    assert snapshot.uses_of(("service.py", "build"))[1].inside == "C.f"


# The type of an expression


@pytest.mark.parametrize(
    "source",
    [
        # stated
        "def f(s: Service): s.chat()",
        "def f(s: 'Service'): s.chat()",
        "def f(s: service.Service): s.chat()",
        "def f(s: Service | None): s.chat()",
        "def f(s: None | Service): s.chat()",
        "def f(s: Optional[Service]): s.chat()",
        "def f(s: typing.Optional['Service']): s.chat()",
        "def f(s: Annotated[Service, 'x | y']): s.chat()",
        "def f(s: Annotated[Service | None, 1]): s.chat()",
        "def f(*, s: Final[Service]): s.chat()",
        "def f(s: type[Service]): s().chat()",
        "s: ClassVar[Service] = x\ns.chat()",
        "def f(s: Service):\n    s = x()\n    s.chat()",
        # constructed and returned
        "Service().chat()",
        "s = Service(); s.chat()",
        "def f():\n    s = None\n    s = Service()\n    s.chat()",
        "s = build(); s.chat()",
        "s = find(); s.chat()",
        "s = service.build(); s.chat()",
        "async def f(): (await load()).chat()",
        "async def f():\n    s = await load()\n    s.chat()",
        "Service.make().chat()",
        "Service().parent.chat()",
        "Service().parent.parent.chat()",
        "Service.chat(x, y)",
        "def f(s: Service | None):\n    t = s or Service()\n    t.chat()",
        "def f(s: Service):\n    t = s if x else None\n    t.chat()",
        "if (s := build()): s.chat()",
        "def f():\n    s = build()\n    return lambda: s.chat()",
        "s = cast('Service', x); s.chat()",
        # several of them
        "def f(xs: list[Service]):\n    for s in xs: s.chat()",
        "def f(xs: list[Service] | None): xs[0].chat()",
        "def f(xs: Sequence[Service]): xs[1:][0].chat()",
        "def f(xs: Iterable['Service']): [s.chat() for s in xs]",
        "def f(xs: tuple[Service, ...]): any(s.chat() for s in xs)",
        "def f(xs: tuple[int, Service]): xs[1].chat()",
        "def f(xs: tuple[int, Service]):\n    n, s = xs\n    s.chat()",
        "def f(xs: dict[str, Service]): xs['a'].chat()",
        "def f(xs: dict[str, Service]):\n    for s in xs.values(): s.chat()",
        "def f(xs: dict[str, Service]):\n    for k, s in xs.items(): s.chat()",
        "def f(xs: list[Service]):\n    for i, s in enumerate(xs): s.chat()",
        "xs = [Service() for _ in y]\nxs[0].chat()",
        "n, s = 1, Service()\ns.chat()",
    ],
)
def test_a_method_is_followed_through_the_stated_type(source: str) -> None:
    source = (
        "import service, typing\n"
        "from service import Service, build, find, load\n"
        f"{source}\n"
    )
    last = source.count("\n")

    assert chat_lines(source) == [last]


@pytest.mark.parametrize(
    "source",
    [
        "def f(s): s.chat()",
        "def f(s: Service | Other): s.chat()",
        "def f(s: Service | str): s.chat()",
        "def f(x):\n    s = Service() if x else Other()\n    s.chat()",
        "def f(x):\n    s = Service()\n    s = Other()\n    s.chat()",
        "def f(x):\n    s = Service()\n    s = x\n    s.chat()",
        "def f(x):\n    s = Service()\n    for s in x: s.chat()",
        "def f(s: Service):\n    s = Other()\n    s.chat()",
        "def f(x):\n    s = s.parent\n    s.chat()",
        "def f(xs: list[Service]): xs.chat()",
        "def f(xs: tuple[int, Service]): xs[0].chat()",
        "def f(xs: dict[Service, int]): xs[0].chat()",
        "def f(s: 'not a type'): s.chat()",
        "def f(s: Literal['Service']): s.chat()",
        "chat()",
    ],
)
def test_an_unsure_type_is_not_a_use(source: str) -> None:
    source = f"from service import Other, Service, build\n{source}\n"

    assert chat_lines(source) == []


@pytest.mark.parametrize(
    "assigned",
    [
        "self._s = s",
        "self._s = Service()",
        "self._s = build()",
        "self._s = s or Service()",
        "self._s: Service = x",
        "self._s: Service | None = None",
        "self._s = None; self._s = Service()",
        "self._s = Service().parent",
    ],
)
def test_a_type_assigned_to_self(assigned: str) -> None:
    source = f"""
    from service import Other, Service, build

    class C:
        def __init__(self, s: Service, x):
            {assigned}

        def f(self):
            self._s.chat()

    class D(C):
        def g(self):
            self._s.chat()

    def h(c: C):
        c._s.chat()
    """

    assert chat_lines(source) == [8, 12, 15]


def test_two_types_assigned_to_self_are_unknown() -> None:
    source = """
    from service import Other, Service

    class C:
        def __init__(self):
            self._s = Service()

        def reset(self):
            self._s = Other()

        def f(self):
            self._s.chat()
    """

    assert chat_lines(source) == []


def test_annotated_class_fields() -> None:
    source = """
    from dataclasses import dataclass
    from service import Service

    @dataclass
    class Job:
        service: Service
        others: list[Service]
        name = "x"

    def f(job: Job):
        job.service.chat()
        job.others[0].chat()
        job.name.chat()
        Service().config.check()
    """

    assert chat_lines(source) == [11, 12]
    assert chat_lines(source, "Config.check") == [14]


def test_self_and_cls() -> None:
    snapshot = graph(
        {
            "a.py": """
            class A:
                def __init__(self): self.run()
                def run(self): ...
                @classmethod
                def make(cls): return cls().run()
                @classmethod
                def again(cls): cls.make()
                @staticmethod
                def fixed(self): self.run()
                def outer(self):
                    def inner(): self.run()
            """,
        },
    )

    assert places(snapshot, "a.py", "A.run") == [
        ("a.py", 2, "call"),
        ("a.py", 5, "call"),
        ("a.py", 11, "call"),
    ]
    assert places(snapshot, "a.py", "A.make") == [("a.py", 7, "call")]


def test_self_as_a_return_type() -> None:
    snapshot = graph(
        {
            "a.py": """
            from typing import Self

            class A:
                def __enter__(self) -> Self: ...
                def step(self) -> Self: ...

            class B(A):
                def end(self): ...

            B().step().end()
            with B() as b:
                b.end()
            """,
        },
    )

    assert places(snapshot, "a.py", "B.end") == [
        ("a.py", 10, "call"),
        ("a.py", 12, "call"),
    ]


def test_a_type_variable_for_self_as_a_return_type() -> None:
    snapshot = graph(
        {
            "a.py": """
            from typing import TypeVar

            T = TypeVar("T", bound="A")

            class A:
                def __enter__(self: T) -> T: ...

            class B(A):
                def end(self): ...

            with B() as b:
                b.end()
            """,
        },
    )

    assert places(snapshot, "a.py", "B.end") == [("a.py", 12, "call")]


@pytest.mark.parametrize("written", ["self.__class__", "type(self)"])
def test_the_class_of_an_object(written: str) -> None:
    snapshot = graph(
        {
            "a.py": f"""
            class A:
                def __init__(self, size): ...
                def copy(self):
                    return {written}(1)
            """,
        },
    )

    assert places(snapshot, "a.py", "A") == [("a.py", 4, "call")]
    assert places(snapshot, "a.py", "A.__init__") == [("a.py", 4, "call")]


def test_the_setter_of_a_property_is_not_a_use_of_it() -> None:
    snapshot = graph(
        {
            "a.py": """
            class A:
                @property
                def size(self) -> int: ...
                @size.setter
                def size(self, value: int) -> None: ...

            A().size = 1
            """,
        },
    )

    assert places(snapshot, "a.py", "A.size") == [("a.py", 7, "name")]


def test_a_context_manager_function() -> None:
    source = """
    from contextlib import contextmanager
    from service import Service

    @contextmanager
    def opened() -> Iterator[Service]: ...

    with opened() as s:
        s.chat()
    """

    assert chat_lines(source) == [8]


def test_a_caught_exception_has_its_own_name_in_each_handler() -> None:
    snapshot = graph(
        {
            "a.py": """
            class A(Exception):
                def why(self): ...

            class B(Exception):
                def why(self): ...

            try: ...
            except A as error: error.why()
            except B as error: error.why()
            except (A, B) as error: error.why()
            """,
        },
    )

    assert places(snapshot, "a.py", "A.why") == [("a.py", 8, "call")]
    assert places(snapshot, "a.py", "B.why") == [("a.py", 9, "call")]


# Classes


def test_calling_a_class_calls_its_init_too() -> None:
    snapshot = graph(
        {
            "service.py": SERVICE,
            "main.py": """
            from service import Service

            class Sub(Service): ...

            Sub(1)
            Service
            """,
        },
    )

    assert places(snapshot, "service.py", "Service.__init__") == [
        ("main.py", 5, "call"),
    ]
    assert places(snapshot, "main.py", "Sub") == [("main.py", 5, "call")]


def test_inherited_methods_and_super() -> None:
    snapshot = graph(
        {
            "base.py": """
            class Base:
                def __init__(self): ...
                def run(self): ...
                def stop(self): ...
            """,
            "main.py": """
            import base

            class Sub(base.Base):
                def __init__(self):
                    super().__init__()

                def run(self):
                    super().run()
                    self.stop()

            Sub().stop()
            """,
        },
    )

    assert places(snapshot, "base.py", "Base.__init__") == [
        ("main.py", 5, "call"),
    ]
    assert places(snapshot, "base.py", "Base.run") == [("main.py", 8, "call")]
    assert places(snapshot, "base.py", "Base.stop") == [
        ("main.py", 9, "call"),
        ("main.py", 11, "call"),
    ]
    # super() names the base's method, never the one it is written in.
    assert places(snapshot, "main.py", "Sub.run") == []


def test_the_order_of_base_classes_is_pythons() -> None:
    snapshot = graph(
        {
            "a.py": """
            class A:
                def run(self): ...

            class B(A): ...

            class C(A):
                def run(self): ...

            class D(B, C): ...

            D().run()
            """,
        },
    )

    (use,) = snapshot.uses_of(("a.py", "C.run"))

    assert (use.line, use.through) == (11, None)
    assert [
        (use.line, use.through)
        for use in snapshot.uses_of(("a.py", "A.run"))
    ] == [(11, "A")]


def test_classes_that_inherit_from_each_other_do_no_harm() -> None:
    snapshot = graph(
        {
            "a.py": """
            class A(B): ...

            class B(A):
                def run(self): self.run()
            """,
        },
    )

    assert places(snapshot, "a.py", "B.run") == [("a.py", 4, "call")]


def test_a_base_method_and_its_overrides() -> None:
    files = {
        "store.py": """
        class Store:
            def search(self): ...

        class Chroma(Store):
            def search(self): ...

        class Special(Chroma):
            def search(self): ...

        class Fake(Store):
            def search(self): ...
        """,
        "main.py": """
        from store import Chroma, Store

        def any_store(store: Store): store.search()

        def one(store: Chroma): store.search()

        def named(store): Store.search(store)
        """,
    }
    snapshot = graph(files)

    def found(name: str) -> list[tuple[int, str | None]]:
        return [
            (use.line, use.through)
            for use in snapshot.uses_of(("store.py", name))
        ]

    assert found("Store.search") == [(3, None), (5, "Store"), (7, None)]
    assert found("Chroma.search") == [(3, "Store"), (5, None)]
    assert found("Special.search") == [(3, "Store"), (5, "Chroma")]
    assert found("Fake.search") == [(3, "Store")]

    assert snapshot.related(("store.py", "Store.search")) == (
        ("store.py", "Chroma.search"),
        ("store.py", "Fake.search"),
        ("store.py", "Special.search"),
    )
    assert snapshot.related(("store.py", "Fake.search")) == (
        ("store.py", "Store.search"),
    )
    assert snapshot.related(("store.py", "Store")) == ()


def test_an_inherited_method_reaches_only_overrides_below_the_type() -> None:
    snapshot = graph(
        {
            "a.py": """
            class Base:
                def run(self): ...

            class Left(Base): ...

            class LeftChild(Left):
                def run(self): ...

            class Right(Base):
                def run(self): ...

            def f(left: Left): left.run()
            """,
        },
    )

    assert len(snapshot.uses_of(("a.py", "Base.run"))) == 1
    assert len(snapshot.uses_of(("a.py", "LeftChild.run"))) == 1
    assert snapshot.uses_of(("a.py", "Right.run")) == ()


def test_constructors_and_private_names_are_not_overrides() -> None:
    snapshot = graph(
        {
            "a.py": """
            class A:
                def __init__(self): self.__own()
                def __own(self): ...

            class B(A):
                def __init__(self): ...
                def __own(self): ...

            A()
            """,
        },
    )

    assert snapshot.uses_of(("a.py", "B.__init__")) == ()
    assert snapshot.uses_of(("a.py", "B.__own")) == ()


# Tests


def test_fixtures_are_used_by_parameters() -> None:
    snapshot = graph(
        {
            "tests/conftest.py": """
            import pytest

            @pytest.fixture
            def root(): ...

            @pytest.fixture()
            def project(root): ...

            @pytest.fixture(name="client")
            def make_client(): ...
            """,
            "tests/unit/conftest.py": """
            from pytest import fixture

            @fixture
            def project(project): ...
            """,
            "tests/unit/test_a.py": """
            import pytest

            @pytest.fixture
            def local(project): ...

            def test_one(local, client, unknown): ...

            class TestMany:
                @pytest.fixture
                def local(self): ...

                def test_two(self, local, root): ...

            def helper(root): ...

            @pytest.mark.parametrize(("root", "x"), [(1, 2)])
            def test_three(root, x): ...

            @pytest.mark.usefixtures("client")
            def test_four(): ...
            """,
            "other/test_b.py": "def test_five(root): ...",
        },
    )
    unit = "tests/unit/test_a.py"

    assert places(snapshot, "tests/conftest.py", "root") == [
        ("tests/conftest.py", 7, "test"),
        (unit, 12, "test"),
    ]
    assert places(snapshot, "tests/conftest.py", "project") == [
        ("tests/unit/conftest.py", 4, "test"),
    ]
    assert places(snapshot, "tests/unit/conftest.py", "project") == [
        (unit, 4, "test"),
    ]
    assert places(snapshot, "tests/conftest.py", "make_client") == [
        (unit, 6, "test"),
        (unit, 19, "test"),
    ]
    assert places(snapshot, unit, "local") == [(unit, 6, "test")]
    assert places(snapshot, unit, "TestMany.local") == [(unit, 12, "test")]


@pytest.mark.parametrize(
    ("call", "name"),
    [
        ('monkeypatch.setattr("app.service.build", x)', "build"),
        ('monkeypatch.setattr("app.service.Service.chat", x)', "Service.chat"),
        ('patch("app.service.build")', "build"),
        ('mock.patch("app.service.Service")', "Service"),
        ('patch("app.main.build")', "build"),
        ('monkeypatch.setattr(service, "build", x)', "build"),
        ('monkeypatch.setattr(service.Service, "chat", x)', "Service.chat"),
        ('patch.object(service.Service, "chat")', "Service.chat"),
        ('monkeypatch.setattr(service.build(), "chat", x)', "Service.chat"),
    ],
)
def test_patching_with_a_fixed_string(call: str, name: str) -> None:
    snapshot = graph(
        {
            "app/__init__.py": "",
            "app/service.py": SERVICE,
            "app/main.py": "from app.service import build",
            "test_a.py": f"from app import service\ndef test_a(): {call}\n",
        },
    )

    assert [
        (use.path, use.line, use.kind, use.inside)
        for use in snapshot.uses_of(("app/service.py", name))
        if use.kind == "test"
    ] == [("test_a.py", 2, "test", "test_a")]


@pytest.mark.parametrize(
    "call",
    [
        "patch(name)",
        'patch("app.service.missing")',
        'patch("build")',
        'patch("json.build")',
        'patch(f"app.service.build")',
        'setattr(x, "build", 1)',
    ],
)
def test_patching_something_else(call: str) -> None:
    snapshot = graph(
        {
            "app/__init__.py": "",
            "app/service.py": SERVICE,
            "test_a.py": f"def test_a(): {call}\n",
        },
    )

    assert snapshot.uses_of(("app/service.py", "build")) == ()


# Names passed on by other files


@pytest.mark.parametrize(
    ("init", "main"),
    [
        ("from .service import build", "from pkg import build\nbuild()"),
        ("from .service import *", "from pkg import build\nbuild()"),
        ("from .service import build as b", "from pkg import b\nb()"),
        ("from . import service", "from pkg import service\nservice.build()"),
        ("", "from pkg import service\nservice.build()"),
        ("", "from pkg import service as s\ns.build()"),
        ("", "import pkg.service\npkg.service.build()"),
        ("", "import pkg.service as s\ns.build()"),
        ("", "from pkg.service import *\nbuild()"),
        ("from .service import build", "import pkg\npkg.build()"),
        ("from .service import build", "from pkg import *\nbuild()"),
        ("", "import pkg.other\npkg.other.build()"),
        ("", "from pkg.other import build\nbuild()"),
        (
            "",
            "try:\n    from pkg.service import build\n"
            "except ImportError:\n    build = None\nbuild()",
        ),
    ],
)
def test_a_name_is_followed_to_the_defining_file(init: str, main: str) -> None:
    snapshot = graph(
        {
            "pkg/__init__.py": init,
            "pkg/service.py": SERVICE,
            "pkg/other.py": "from pkg.service import build",
            "main.py": main,
        },
    )

    assert [
        (use.path, use.line)
        for use in snapshot.uses_of(("pkg/service.py", "build"))
        if use.kind == "call"
    ] == [("main.py", main.count("\n") + 1)]


def test_a_function_named_like_its_file() -> None:
    snapshot = graph(
        {
            "pkg/__init__.py": "from .search import search",
            "pkg/search.py": "def search(): ...",
            "main.py": """
            from pkg import search
            from pkg.search import search as again

            search()
            again()
            """,
        },
    )

    assert [
        use.line
        for use in snapshot.uses_of(("pkg/search.py", "search"))
        if use.kind == "call"
    ] == [4, 5]


def test_two_modules_imported_on_one_line() -> None:
    snapshot = graph(
        {
            "a.py": "def run(): ...",
            "b.py": "def run(): ...",
            "main.py": "import a, b\na.run()\nb.run()",
        },
    )

    assert places(snapshot, "a.py", "run") == [("main.py", 2, "call")]
    assert places(snapshot, "b.py", "run") == [("main.py", 3, "call")]


def test_a_name_from_one_of_two_places_is_unsure() -> None:
    snapshot = graph(
        {
            "a.py": "def run(): ...",
            "b.py": "def run(): ...",
            "main.py": """
            try:
                from a import run
            except ImportError:
                from b import run
            run()
            """,
        },
    )

    assert places(snapshot, "a.py", "run") == [("main.py", 2, "import")]
    assert places(snapshot, "b.py", "run") == [("main.py", 4, "import")]


def test_files_that_import_each_other() -> None:
    snapshot = graph(
        {
            "a.py": "from b import x\nx()",
            "b.py": "from a import x",
        },
    )

    assert snapshot.uses_in("a.py") == ()


def test_files_that_import_everything_from_each_other() -> None:
    names = [f"m{number}" for number in range(12)]
    files = {
        f"{name}.py": "\n".join(
            f"from {other} import *" for other in names if other != name
        )
        + "\nmissing()\nfound()\n"
        for name in names
    }
    files["m0.py"] += "def found(): ...\n"
    snapshot = graph(files)

    assert len(snapshot.uses_of(("m0.py", "found"))) == 12


def test_module_values_are_used() -> None:
    snapshot = graph(
        {
            "a.py": "from service import Service\nshared = Service()\nLIMIT = 3",
            "service.py": SERVICE,
            "main.py": """
            from a import LIMIT, shared

            shared.chat()
            print(LIMIT)
            """,
        },
    )

    assert places(snapshot, "service.py", "Service.chat") == [
        ("main.py", 3, "call"),
    ]
    assert places(snapshot, "a.py", "LIMIT") == [
        ("main.py", 1, "import"),
        ("main.py", 4, "name"),
    ]


def test_an_annotation_in_quotes_is_a_type_use() -> None:
    source = """
    from service import Service

    def f(a: "Service", b: 'list[Service]') -> "Service | None": ...
    """
    snapshot = graph({"service.py": SERVICE, "main.py": source})

    assert ("main.py", 3, "type") in places(
        snapshot,
        "service.py",
        "Service",
    )


def test_what_stands_beside_the_type_in_annotated_is_no_type() -> None:
    source = """
    from service import Service, build

    def route(s: Annotated[Service, Depends(build)]): ...
    """
    snapshot = graph({"service.py": SERVICE, "main.py": source})

    assert places(snapshot, "service.py", "build")[1:] == [
        ("main.py", 3, "name"),
    ]


# Awkward files


def test_a_very_deep_file_keeps_what_was_found() -> None:
    deep = "x = " + "(" * 90 + "build()" + ")" * 90
    chain = "y = build()" + ".parent" * 1200
    nested = "z = " + "[" * 90 + "build()" + "]" * 90
    snapshot = graph(
        {
            "service.py": SERVICE,
            "main.py": "\n".join(
                ["from service import build", deep, chain, nested, "build()"],
            ),
        },
    )

    assert ("main.py", 5, "call") in places(snapshot, "service.py", "build")
    assert "main.py" in snapshot.partly_read


def test_many_elifs_and_long_sums_are_read() -> None:
    source = "\n".join(
        [
            "from service import build",
            "if a: ...",
            *(["elif a: build()"] * 900),
            "x = " + " + ".join(["build()"] * 900),
        ],
    )
    snapshot = graph({"service.py": SERVICE, "main.py": source})

    assert len(snapshot.uses_of(("service.py", "build"))) == 902


# This repository


@lru_cache(maxsize=1)
def this_repository() -> Snapshot:
    return build_snapshot(
        {
            path.relative_to(BACKEND).as_posix(): path.read_text("utf-8")
            for folder in ("app", "tests")
            for path in (BACKEND / folder).rglob("*.py")
        },
        Readings(),
    )


def test_chat_service_is_used_by_the_api_and_mcp() -> None:
    users = {
        use.path
        for use in this_repository().uses_of(
            ("app/chat/service.py", "ChatService.chat"),
        )
    }

    assert {"app/api/routes/chat.py", "app/mcp_server/server.py"} <= users


def test_a_store_lists_its_implementations() -> None:
    related = this_repository().related(
        ("app/indexing/stores.py", "VectorStore.search"),
    )

    assert ("app/indexing/chroma_store.py", "ChromaVectorStore.search") in related
    assert ("tests/api/test_workflows.py", "FakeVectorStore.search") in related
