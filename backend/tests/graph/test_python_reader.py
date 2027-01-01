"""Tests for reading Python source into definitions, imports and uses."""

import sys
import textwrap
import threading
import warnings
from pathlib import Path

import pytest

from app.graph import python_reader
from app.graph.python_reader import read_python
from app.workspace.symbols import PythonSymbolExtractor
from app.graph.syntax import (
    Definition,
    FileSyntax,
    ImportRef,
    Parameter,
    Unreadable,
)


def read(source: str, path: str = "pkg/mod.py") -> FileSyntax:
    return read_python(path, textwrap.dedent(source).lstrip("\n"))


def definition(syntax: FileSyntax, qualified_name: str) -> Definition:
    (found,) = (
        item
        for item in syntax.definitions
        if item.qualified_name == qualified_name
    )

    return found


def test_parameters_of_every_kind() -> None:
    syntax = read(
        """
        def f(a, /, b=1, *, c, d=2, **k): ...
        def g(x, *args): ...
        """,
    )

    assert definition(syntax, "f").parameters == (
        Parameter("a", "positional", True, is_positional_only=True),
        Parameter("b", "positional", False),
        Parameter("c", "keyword", True),
        Parameter("d", "keyword", False),
        Parameter("k", "kwargs", False),
    )
    assert definition(syntax, "g").parameters == (
        Parameter("x", "positional", True),
        Parameter("args", "args", False),
    )


def test_method_leaves_out_self_and_classmethod_leaves_out_cls() -> None:
    syntax = read(
        """
        class C:
            def m(self, a): ...
            @classmethod
            def c(cls, a): ...
            @staticmethod
            def s(first, a): ...
            def only_star(*args): ...
        """,
    )

    assert definition(syntax, "C.m").parameters == (
        Parameter("a", "positional", True),
    )
    assert definition(syntax, "C.c").parameters == (
        Parameter("a", "positional", True),
    )
    assert definition(syntax, "C.s").parameters == (
        Parameter("first", "positional", True),
        Parameter("a", "positional", True),
    )
    assert definition(syntax, "C.only_star").parameters == (
        Parameter("args", "args", False),
    )


def test_classes_and_values_have_no_parameters() -> None:
    syntax = read(
        """
        class C: ...
        X = 1
        """,
    )

    assert definition(syntax, "C").parameters is None
    assert definition(syntax, "X").parameters is None


def test_kinds_async_and_lines_with_decorators() -> None:
    syntax = read(
        """
        import functools

        @functools.cache
        class C:
            def m(self): ...

        @router.post("/x")
        @other
        async def route(a):
            return a
        """,
    )

    klass = definition(syntax, "C")
    method = definition(syntax, "C.m")
    route = definition(syntax, "route")

    assert (klass.kind, klass.line, klass.end_line) == ("class", 3, 5)
    assert (method.kind, method.name, method.line) == ("method", "m", 5)
    assert route.kind == "function"
    assert route.is_async
    assert (route.line, route.end_line) == (7, 10)
    assert not method.is_async


def test_called_by_is_the_first_decorator_written_as_attribute_call() -> None:
    syntax = read(
        """
        @plain
        @cached()
        @router.post("/x")
        @app.get("/y")
        def route(): ...

        @router.post
        def not_a_call(): ...
        """,
    )

    assert definition(syntax, "route").called_by == "@router.post"
    assert definition(syntax, "not_a_call").called_by is None


def test_definitions_inside_if_try_with_but_not_inside_functions() -> None:
    syntax = read(
        """
        if TYPE_CHECKING:
            class A: ...
        try:
            def b(): ...
        except ImportError:
            def c(): ...
        else:
            def d(): ...
        finally:
            def e(): ...
        with ctx():
            def f(): ...
        def outer():
            def inner(): ...
            class Inner: ...
        class K:
            if flag:
                def m(self): ...
        """,
    )

    assert [item.qualified_name for item in syntax.definitions] == [
        "A",
        "b",
        "c",
        "d",
        "e",
        "f",
        "outer",
        "K",
        "K.m",
    ]


def test_top_level_assignments_are_values() -> None:
    syntax = read(
        """
        A = 1
        b, (c, *d) = f()
        e = g = 2
        h: int = 3
        i: int
        obj.attr = 4
        items[0] = 5
        if flag:
            j = 6

        class K:
            inside = 1

        def fn():
            local = 1
        """,
    )

    values = [
        (item.name, item.line)
        for item in syntax.definitions
        if item.kind == "value"
    ]

    assert values == [
        ("A", 1),
        ("b", 2),
        ("c", 2),
        ("d", 2),
        ("e", 3),
        ("g", 3),
        ("h", 4),
        ("i", 5),
        ("j", 9),
    ]
    assert definition(syntax, "A").end_line == 1


def test_parenthesised_import_gives_one_ref_per_name() -> None:
    syntax = read(
        """
        from app.chat.models import (
            First,
            Second as Other,
            Third,
        )
        """,
    )

    assert syntax.imports == (
        ImportRef("app.chat.models", 0, "First", None, 2, 5),
        ImportRef("app.chat.models", 0, "Second", "Other", 3, 5),
        ImportRef("app.chat.models", 0, "Third", None, 4, 5),
    )


def test_relative_levels() -> None:
    syntax = read(
        """
        from . import sibling
        from .models import A
        from .. import up
        from ...deep.mod import B
        from . import *
        """,
    )

    assert [
        (item.module, item.level, item.name) for item in syntax.imports
    ] == [
        ("", 1, "sibling"),
        ("models", 1, "A"),
        ("", 2, "up"),
        ("deep.mod", 3, "B"),
        ("", 1, "*"),
    ]


def test_plain_import_and_alias() -> None:
    syntax = read(
        """
        import os, sys as system
        import a.b as c
        """,
    )

    assert syntax.imports == (
        ImportRef("os", 0, None, None, 1, 1),
        ImportRef("sys", 0, None, "system", 1, 1),
        ImportRef("a.b", 0, None, "c", 2, 2),
    )


def test_imports_anywhere_including_functions_and_type_checking() -> None:
    syntax = read(
        """
        from typing import TYPE_CHECKING

        if TYPE_CHECKING:
            from app.x import Y

        def f():
            import json
            class K:
                def m(self):
                    from app.z import W
        """,
    )

    assert [(item.module, item.name) for item in syntax.imports] == [
        ("typing", "TYPE_CHECKING"),
        ("app.x", "Y"),
        ("json", None),
        ("app.z", "W"),
    ]


def test_dynamic_imports_with_a_fixed_string() -> None:
    syntax = read(
        """
        import importlib

        a = importlib.import_module("a.b")
        b = __import__("c.d")
        name = "e"
        c = importlib.import_module(name)
        d = importlib.import_module(f"x.{name}")
        """,
    )

    assert syntax.imports[1:] == (
        ImportRef("a.b", 0, None, None, 3, 3, binds=False),
        ImportRef("c.d", 0, None, None, 4, 4, binds=False),
    )
    assert len(syntax.imports) == 3


def test_module_use_of_a_from_imported_module() -> None:
    syntax = read(
        """
        from app import indexing
        import os.path
        import json as j

        def f():
            indexing.indexer.X()
            return os.path.join("a"), j.dumps({})
        """,
    )

    assert syntax.module_uses == (
        ("indexing.indexer.X", 6),
        ("os.path.join", 7),
        ("j.dumps", 7),
    )


def test_a_name_that_is_not_an_import_is_not_a_module_use() -> None:
    syntax = read(
        """
        from app import indexing

        def param(indexing):
            return indexing.x

        def local():
            indexing = make()
            return indexing.x

        def comprehension():
            return [indexing.x for indexing in items]

        def uses_import():
            return indexing.real

        class K:
            indexing = 1
            value = indexing.y

            def method(self):
                return indexing.fromclassscope
        """,
    )

    assert syntax.module_uses == (
        ("indexing.real", 14),
        ("indexing.fromclassscope", 21),
    )


def test_plain_attribute_chains_on_other_names_are_not_module_uses() -> None:
    syntax = read(
        """
        from app import indexing

        self.x = 1
        indexing
        indexing.make().later.y
        """,
    )

    assert syntax.module_uses == (("indexing.make", 5),)


def test_exports_stay_empty_and_file_fields() -> None:
    syntax = read("x = 1\n", path="a/b.py")

    assert syntax.path == "a/b.py"
    assert syntax.language == "python"
    assert syntax.exports == ()
    assert not syntax.partly_read


def test_syntax_python_cannot_read_raises_unreadable() -> None:
    with pytest.raises(Unreadable) as caught:
        read_python("a.py", "except ValueError, TypeError:\n")

    assert caught.value.reason == "syntax this Python cannot read"

    with pytest.raises(Unreadable):
        read_python("a.py", "def f(:\n")

    with pytest.raises(Unreadable):
        read_python("a.py", "x = 1\0\n")


def test_py314_unparenthesised_except_is_unreadable_here() -> None:
    source = "try:\n    pass\nexcept ValueError, TypeError:\n    pass\n"

    if sys.version_info >= (3, 14):
        read_python("a.py", source)

        return

    with pytest.raises(Unreadable):
        read_python("a.py", source)


def test_extreme_nesting_is_unreadable_not_a_crash() -> None:
    # Python's parser accepts this long chain; walking its tree runs
    # past the recursion limit.
    source = "x = " + " + ".join(["a.b"] * 20000) + "\n"

    with pytest.raises(Unreadable) as caught:
        read_python("a.py", source)

    assert caught.value.reason == "this file is too deeply nested to read"


def test_too_many_brackets_is_unreadable() -> None:
    source = "x = " + "(" * 3000 + "1" + ")" * 3000 + "\n"

    with pytest.raises(Unreadable):
        read_python("a.py", source)


def test_syntax_warnings_do_not_reach_the_user() -> None:
    with warnings.catch_warnings():
        warnings.simplefilter("error")

        syntax = read_python("a.py", 'x = "\\d"\ny = 1 is 1\n')

    assert [item.name for item in syntax.definitions] == ["x", "y"]


def test_crlf_text_keeps_line_numbers() -> None:
    text = "import os\r\n\r\ndef f(a):\r\n    return a\r\n\r\nX = 1\r\n"

    syntax = read_python("a.py", text)

    assert syntax.imports[0].line == 1
    assert (definition(syntax, "f").line, definition(syntax, "f").end_line) == (
        3,
        4,
    )
    assert definition(syntax, "X").line == 6


def test_empty_file() -> None:
    syntax = read_python("a.py", "")

    assert syntax.definitions == ()
    assert syntax.imports == ()
    assert syntax.module_uses == ()


def _deep_sources() -> dict[str, str]:
    elifs = "if a:\n    pass\n" + "".join(
        f"elif a == {index}:\n    pass\n" for index in range(500)
    )

    return {
        "terms": "x = " + " + ".join(['"a"'] * 500) + "\n",
        "elifs": elifs,
        "calls": "q = r" + ".a()" * 200 + "\n",
    }


@pytest.mark.parametrize("kind", ["terms", "elifs", "calls"])
def test_one_deep_expression_does_not_hide_the_definitions(kind: str) -> None:
    source = _deep_sources()[kind] + "\ndef keep(): ...\n"

    syntax = read_python("a.py", source)

    assert definition(syntax, "keep").line > 1


@pytest.mark.parametrize("kind", ["terms", "elifs", "calls"])
def test_deep_expression_on_an_already_deep_stack(kind: str) -> None:
    source = _deep_sources()[kind] + "\nimport json\ndef keep(): ...\n"

    def go(depth: int) -> FileSyntax:
        if depth:
            return go(depth - 1)

        return read_python("a.py", source)

    syntax = go(500)

    assert [item.name for item in syntax.definitions][-1] == "keep"
    assert syntax.imports[-1].module == "json"


def test_symbol_extractor_still_finds_symbols_beside_deep_code(
    tmp_path: Path,
) -> None:
    extractor = PythonSymbolExtractor()

    for kind, body in _deep_sources().items():
        file = tmp_path / f"{kind}.py"
        file.write_text(body + "\ndef keep(): ...\n", encoding="utf-8")

        symbols = extractor.extract(file, f"{kind}.py", file.read_text())

        assert symbols is not None
        assert [symbol.name for symbol in symbols] == ["keep"]


def test_deep_module_use_walk_marks_the_file_partly_read() -> None:
    source = "import m\nx = m" + ".a()" * 400 + "\ndef keep(): ...\n"

    syntax = read_python("a.py", source)

    assert syntax.partly_read
    assert definition(syntax, "keep")
    assert syntax.imports[0].module == "m"


def test_ordinary_file_is_not_partly_read() -> None:
    assert not read("import m\nm.f()\n").partly_read


def test_threads_leave_the_warning_filters_alone() -> None:
    before = list(warnings.filters)
    source = 'x = "\\d"\n' * 3000

    def work() -> None:
        for _ in range(5):
            read_python("a.py", source)

    threads = [threading.Thread(target=work) for _ in range(8)]

    for thread in threads:
        thread.start()

    for thread in threads:
        thread.join()

    assert warnings.filters == before


def test_called_by_is_only_ever_a_chain_of_names() -> None:
    source = "".join(
        [
            '@Client("AI" + "za").route("/x")\n',
            '@b().c("/y")\n',
            '@a.b.c("/z")\n',
            "def f(): ...\n",
            '@Client("k").route("/x")\n',
            "def g(): ...\n",
        ],
    )

    syntax = read_python("a.py", source)

    assert definition(syntax, "f").called_by == "@a.b.c"
    assert definition(syntax, "g").called_by is None


def test_a_name_imported_in_a_try_is_an_import_even_if_also_assigned() -> None:
    syntax = read(
        """
        try:
            import json5 as j
        except ImportError:
            j = None

        def f():
            return j.loads("{}")
        """,
    )

    assert syntax.module_uses == (("j.loads", 7),)


def test_type_parameter_bounds_are_visited() -> None:
    syntax = read(
        """
        import m

        class G[T: m.B]: ...

        def f[T: m.C, U: (m.D, int)](a: T): ...

        def g[m](a): return m.x
        """,
    )

    assert syntax.module_uses == (
        ("m.B", 3),
        ("m.C", 5),
        ("m.D", 5),
    )


def test_first_iterable_of_a_comprehension_is_in_the_outer_scope() -> None:
    syntax = read(
        """
        import idx

        a = [idx.x for idx in idx.items]
        b = [i for i in range(3) for idx in idx.second]
        """,
    )

    assert syntax.module_uses == (("idx.items", 3),)


def test_a_leading_byte_order_mark_is_dropped() -> None:
    syntax = read_python("a.py", "\ufeffimport os\nX = 1\n")

    assert syntax.imports[0].line == 1
    assert definition(syntax, "X").line == 2


def test_top_level_type_alias_is_a_value() -> None:
    syntax = read(
        """
        import m

        type T = m.X
        """,
    )

    alias = definition(syntax, "T")

    assert (alias.kind, alias.line, alias.parameters) == ("value", 3, None)
    assert syntax.module_uses == (("m.X", 3),)


ANY = {"file", "name"}
NOTHING: set[str] = set()


@pytest.mark.parametrize(
    ("handlers", "may_fail"),
    [
        ("except ImportError: x = None", ANY),
        ("except (KeyError, ImportError): x = None", ANY),
        ("except (Exception, ImportError): x = None", ANY),
        ("except builtins.ImportError: x = None", ANY),
        ("except* ImportError: x = None", ANY),
        ("except ImportError:\n    def x(): raise KeyError", ANY),
        ("except KeyError: raise\nexcept ImportError: x = None", ANY),
        ("except ImportError: x = None\nexcept Exception: raise", ANY),
        # Python raises an ImportError for a name that a file lacks.
        ("except ModuleNotFoundError: x = None", {"file"}),
        ("except (ModuleNotFoundError, KeyError): x = None", {"file"}),
        ("except ModuleNotFoundError: raise\nexcept ImportError: ...", {"name"}),
        ("except ModuleNotFoundError: ...\nexcept ImportError: raise", {"file"}),
        ("except ModuleNotFoundError: ...\nexcept ImportError: ...", ANY),
        # It is told that the import is missing, not left to go on.
        ("except ImportError: raise", NOTHING),
        ("except ImportError as e: raise RuntimeError('no') from e", NOTHING),
        ("except ImportError:\n    if y: raise\n    x = None", NOTHING),
        # An earlier one takes the error.
        ("except Exception: raise\nexcept ImportError: x = None", NOTHING),
        ("except Exception: ...\nexcept ImportError: x = None", NOTHING),
        ("except (KeyError, OSError, Exception): raise\nexcept ImportError: ...", NOTHING),
        # Those are there for other errors.
        ("except Exception: x = None", NOTHING),
        ("except BaseException: x = None", NOTHING),
        ("except: x = None", NOTHING),
        ("except KeyError: x = None", NOTHING),
        ("finally: x = None", NOTHING),
    ],
)
def test_an_import_that_the_code_goes_on_without(
    handlers: str,
    may_fail: set[str],
) -> None:
    syntax = read_python("a.py", f"try:\n    from b import x\n{handlers}\n")

    assert [ref.may_fail for ref in syntax.imports] == [may_fail]


@pytest.mark.parametrize(
    ("errors", "may_fail"),
    [
        ("ImportError", ANY),
        ("KeyError, ModuleNotFoundError", {"file"}),
        ("Exception", NOTHING),
        ("KeyError", NOTHING),
    ],
)
def test_an_import_whose_error_is_suppressed(
    errors: str,
    may_fail: set[str],
) -> None:
    syntax = read_python(
        "a.py",
        f"with contextlib.suppress({errors}):\n    from b import x\n",
    )

    assert [ref.may_fail for ref in syntax.imports] == [may_fail]


@pytest.mark.parametrize(
    ("inner", "may_fail"),
    [
        ("except KeyError: ...", ANY),
        ("except ModuleNotFoundError: raise", {"name"}),
        ("except ImportError: raise", NOTHING),
        ("except Exception: raise", NOTHING),
        ("finally: ...", ANY),
    ],
)
def test_the_inner_try_takes_an_error_first(
    inner: str,
    may_fail: set[str],
) -> None:
    syntax = read_python(
        "a.py",
        "try:\n    try:\n        from b import x\n"
        f"    {inner}\nexcept ImportError: ...\n",
    )

    assert [ref.may_fail for ref in syntax.imports] == [may_fail]


def test_only_the_body_of_a_try_is_guarded() -> None:
    syntax = read(
        """
        try:
            def f():
                import a
        except ImportError:
            import b
        else:
            import c
        finally:
            import d
        """,
    )

    assert [ref.may_fail for ref in syntax.imports] == [NOTHING] * 4


def stated(annotation: str) -> str:
    [item] = read_python("a.py", f"def f(a: {annotation}): ...").definitions
    [parameter] = item.parameters or ()

    return parameter.stated_type


@pytest.mark.parametrize(
    ("one", "other"),
    [
        ("dict[str,int]", "dict[ str,\n    int ]"),
        ("'Foo'", "Foo"),
        ("'list[Foo]'", "list['Foo']"),
        ("'a.Foo'", "a.Foo"),
        ("""' Foo |\\n None '""", "Foo | None"),
        ("Optional[Foo]", "Foo | None"),
        ("typing.Optional['Foo']", "'Foo | None'"),
        ("list[Optional[Foo]]", "list[Foo | None]"),
        ("Callable[['Foo'], Optional[int]]", "Callable[[Foo], int | None]"),
        ("Union[Foo, Bar, None]", "Optional[Foo | Bar]"),
        ("None | Foo", "Foo | None"),
        ("Annotated['Foo', 'x']", 'Annotated[Foo, "x"]'),
        ("Literal['a']", 'Literal["a"]'),
        ("tuple[*Foo['Bar']]", "tuple[*Foo[Bar]]"),
    ],
)
def test_one_type_written_in_two_ways(one: str, other: str) -> None:
    assert stated(one) == stated(other)
    assert stated(one).startswith(": ")


@pytest.mark.parametrize(
    ("one", "other"),
    [
        ("Foo", "Bar"),
        ("a.Foo", "b.Foo"),
        ("Foo", "Foo | None"),
        ("dict[Foo, Bar]", "dict[Bar, Foo]"),
        # Text, not the name of a type.
        ("Literal['a']", "Literal[a]"),
        ("Literal['a b']", "Literal['a  b']"),
        ("Annotated[Foo, 'x']", "Annotated[Foo, x]"),
        # Not a type at all: kept as it is.
        ("'not a type'", "'not  a type'"),
    ],
)
def test_two_types_that_are_not_the_same(one: str, other: str) -> None:
    assert stated(one) != stated(other)


def test_what_star_takes_is_written_in_one_form() -> None:
    types = []

    for annotation in ("*tuple['Foo']", "*tuple[Foo]"):
        [item] = read_python("a.py", f"def f(*a: {annotation}): ...").definitions
        types += [each.stated_type for each in item.parameters or ()]

    assert types == [": *tuple[Foo]"] * 2


@pytest.mark.parametrize(
    "annotation",
    [
        # Python refuses to write such a number.
        f"Literal[0x{'f' * 4000}]",
        f"'Literal[0x{'f' * 4000}]'",
        f"Foo | Literal[0x{'f' * 4000}]",
        f"list['Literal[0x{'f' * 4000}]']",
        f"Annotated[Foo, 0x{'f' * 4000}]",
    ],
)
def test_a_type_that_cannot_be_written_is_not_stated(annotation: str) -> None:
    assert stated(annotation) == ""


@pytest.mark.parametrize(
    "error",
    [MemoryError, RecursionError, SyntaxError, ValueError],
)
def test_no_error_about_a_type_stops_the_reader(
    error: type[Exception],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def fail(node: object) -> str:
        raise error

    monkeypatch.setattr("ast.unparse", fail)

    assert stated("a.Foo") == ""


def test_every_kind_of_parameter_states_its_type() -> None:
    [item] = read(
        "def f(a: A, /, b: B, *c: C, d: D, e=1, **g: G): ...",
    ).definitions

    assert [each.stated_type for each in item.parameters or ()] == [
        ": A",
        ": B",
        ": C",
        ": D",
        "",
        ": G",
    ]


@pytest.mark.parametrize(
    "annotation",
    [
        "a" + ".b" * 1500,
        "'" + "a" + ".b" * 1500 + "'",
        "a" + " | b" * 1500,
        "'\\0'",
        "''",
    ],
)
def test_a_strange_type_never_stops_the_reader(annotation: str) -> None:
    try:
        read_python("a.py", f"x: {annotation}")
    except Unreadable:
        pytest.skip("this Python can't parse it")

    [item] = read_python("a.py", f"def f(a: {annotation}): ...").definitions

    assert item.name == "f"


def test_a_long_chain_of_dictionaries_is_read() -> None:
    chain = "x" + ".__dict__" * 1_500

    syntax = read(f"def run(): ...\nglobals()\nvars({chain})\n{chain}[name] = 1\n")

    assert [item.name for item in syntax.definitions] == ["run"]
    assert not syntax.has_unknown_names


def test_too_deep_for_one_of_the_walks_is_unreadable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def too_deep(*_: object) -> None:
        raise RecursionError

    monkeypatch.setattr(python_reader, "made_names", too_deep)

    with pytest.raises(Unreadable, match="too deeply nested"):
        read_python("a.py", "x = 1\n")
