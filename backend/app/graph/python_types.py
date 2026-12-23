"""What the types written in Python code say about a value.

A layer of ``python_names.Names``. Standard library only.
"""

from collections.abc import Mapping

from app.graph.python_imports import Imports
from app.graph.python_terms import (
    Applied,
    Call,
    Either,
    FunctionFacts,
    Imported,
    Member,
    Nothing,
    PythonFile,
    Stated,
    Term,
    Unbound,
    Variable,
)
from app.graph.python_values import (
    NONE,
    SELF,
    UNKNOWN,
    ClassObject,
    Context,
    Fixed,
    Function,
    Instance,
    Keyed,
    Maker,
    Meaning,
    Several,
    Value,
    all_merged,
    merged,
)
from app.graph.resolver import Resolver

_WRAPPERS = frozenset(
    {
        "Annotated",
        "ClassVar",
        "Final",
        "NotRequired",
        "Optional",
        "ReadOnly",
        "Required",
    },
)

_SEVERAL = frozenset(
    {
        "AsyncGenerator",
        "AsyncIterable",
        "AsyncIterator",
        "Collection",
        "Deque",
        "FrozenSet",
        "Generator",
        "Iterable",
        "Iterator",
        "List",
        "MutableSequence",
        "Sequence",
        "Set",
        "deque",
        "frozenset",
        "list",
        "set",
    },
)

_MAPPINGS = frozenset(
    {
        "DefaultDict",
        "Dict",
        "Mapping",
        "MutableMapping",
        "OrderedDict",
        "defaultdict",
        "dict",
    },
)

_CONTEXTS = frozenset(
    {
        "AbstractAsyncContextManager",
        "AbstractContextManager",
        "AsyncContextManager",
        "ContextManager",
    },
)

# Decorators that leave what a call gives as it is written down.
_KEEPERS = frozenset(
    {
        "abstractclassmethod",
        "abstractmethod",
        "abstractproperty",
        "abstractstaticmethod",
        "asynccontextmanager",
        "cache",
        "cached_property",
        "classmethod",
        "contextmanager",
        "final",
        "fixture",
        "lru_cache",
        "overload",
        "override",
        "property",
        "staticmethod",
        "wraps",
    },
)


class Types(Imports):
    """Annotations, and decorators that leave them true."""

    def __init__(
        self,
        files: Mapping[str, PythonFile],
        resolver: Resolver,
    ) -> None:
        super().__init__(files, resolver)
        self._readers.update(
            {
                Stated: self._stated,
                Applied: lambda term: UNKNOWN,
            },
        )

    def _stated(
        self,
        term: Stated,
    ) -> Meaning:
        return Meaning(self._type(term.annotation))

    def _type(
        self,
        term: Term | None,
    ) -> Value | None:
        """What a value is if this annotation is its type."""

        if isinstance(term, Nothing):
            return NONE

        if isinstance(term, Either):
            return all_merged([self._type(item) for item in term.choices])

        if isinstance(term, Applied):
            return self._applied(term)

        meaning = self.meaning(term)

        if isinstance(meaning.value, ClassObject):
            return Instance(meaning.value.of)

        if meaning.target is None and outside_name(term) == "Self":
            return SELF

        return None

    def _applied(
        self,
        term: Applied,
    ) -> Value | None:
        base = self.meaning(term.base)

        if isinstance(base.value, ClassObject):
            return Instance(base.value.of)

        name = outside_name(term.base)
        types = [self._type(item) for item in term.arguments]

        if base.target is not None or not types:
            return None

        if name in _WRAPPERS:
            return types[0]

        if name == "Union":
            return all_merged(types)

        if name in _SEVERAL:
            return Several(types[0])

        if name in _MAPPINGS:
            return Keyed(types[0], types[-1])

        if name in {"tuple", "Tuple"}:
            # ``...`` is the only argument without a term.
            if len(types) == 2 and term.arguments[1] is None:
                return Several(types[0])

            return Fixed(tuple(types))

        if name in {"type", "Type"}:
            return (
                ClassObject(types[0].of, exact=False)
                if isinstance(types[0], Instance)
                else None
            )

        if name == "Callable":
            return Maker(
                types[-1],
                passes_on=self._is_type_variable(term.passes_on),
            )

        if name in {"Awaitable", "Coroutine"}:
            return types[-1]

        return Context(types[0]) if name in _CONTEXTS else None

    def _annotated_result(
        self,
        facts: FunctionFacts,
    ) -> Value | None:
        result: Value | None = NONE

        for annotation in facts.returns:
            result = merged(result, self._type(annotation))

        if result is NONE:
            return None

        if facts.is_context_manager and isinstance(result, Several):
            return Context(result.item)

        return result

    def _keeps(
        self,
        decorator: Term | None,
    ) -> bool:
        """Whether a decorator gives back a function of the same type."""

        meaning = self.meaning(decorator)

        if isinstance(meaning.value, Function):
            return self._is_type_variable(meaning.value.facts.passes_on)

        if isinstance(meaning.value, Maker):
            return meaning.value.passes_on

        if isinstance(decorator, Call):
            decorator = decorator.function
            meaning = self.meaning(decorator)

        return (
            outside_name(decorator) in _KEEPERS
            and meaning.value is None
            and meaning.target is None
        )

    def _is_type_variable(
        self,
        term: Term | None,
    ) -> bool:
        """``T`` of ``def f[T]``, or ``T = TypeVar("T")`` in any file."""

        target = self.meaning(term).target

        if target is not None and target[0] in self._files:
            term = self._files[target[0]].names.get(target[1])

        if not isinstance(term, Variable) or len(term.values) != 1:
            return False

        value = term.values[0]

        if isinstance(value, Call):
            return outside_name(value.function) == "TypeVar"

        return value is None and term.key is None


def outside_name(
    term: Term | None,
) -> str | None:
    """The original name of a builtin or something from a package."""

    if isinstance(term, Variable) and len(term.values) == 1:
        term = term.values[0]

    if isinstance(term, Imported):
        return term.ref.name

    return term.name if isinstance(term, (Unbound, Member)) else None
