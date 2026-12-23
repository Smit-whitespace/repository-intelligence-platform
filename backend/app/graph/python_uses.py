"""Find who uses which Python definition.

``python_scopes`` says what each name stands for within its file. This
file joins those answers: it follows imports to the defining file,
methods through the types the code states, and base classes. Where the
code does not say, or says two different things, there is no use: a
wrong use is worse than a missed one. Standard library only.
"""

import time
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass

from app.graph.python_scopes import (
    Applied,
    Call,
    ClassFacts,
    Display,
    Dotted,
    Either,
    Fixture,
    FunctionFacts,
    Imported,
    Member,
    Nothing,
    Part,
    PythonFile,
    Receiver,
    Site,
    Stated,
    Super,
    Term,
    Unbound,
    Variable,
    read_python_file,
)
from app.graph.resolver import Resolver
from app.graph.syntax import FileSyntax, ImportRef
from app.graph.uses import DefinitionKey, FoundUses, Language, Use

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
_SAME_ITEMS = frozenset(
    {"frozenset", "iter", "list", "reversed", "set", "sorted", "tuple"},
)
_ONE_ITEM = frozenset({"max", "min", "next"})
# Each class has its own: calling one says nothing about the others.
_NOT_OVERRIDES = frozenset(
    {"__init__", "__init_subclass__", "__new__", "__post_init__"},
)


# What an expression can turn out to be. ``None`` means unknown.


@dataclass(frozen=True, slots=True)
class _Module:
    location: str
    """The path without ``.py`` or ``/__init__.py``."""


@dataclass(frozen=True, slots=True)
class _Instance:
    of: ClassFacts


@dataclass(frozen=True, slots=True)
class _ClassObject:
    of: ClassFacts
    # False for ``cls`` and ``type[X]``, which may be a class below it.
    exact: bool = True


@dataclass(frozen=True, slots=True)
class _Bases:
    """``super()`` in a method of this class."""

    of: ClassFacts


@dataclass(frozen=True, slots=True)
class _Function:
    facts: FunctionFacts
    receiver: ClassFacts | None = None


@dataclass(frozen=True, slots=True)
class _Several:
    item: "_Value | None"


@dataclass(frozen=True, slots=True)
class _Fixed:
    """A tuple of known length."""

    items: tuple["_Value | None", ...]


@dataclass(frozen=True, slots=True)
class _Mapping:
    key: "_Value | None"
    item: "_Value | None"


@dataclass(frozen=True, slots=True)
class _Context:
    """What ``with`` gives is ``entered``."""

    entered: "_Value | None"


@dataclass(frozen=True, slots=True)
class _Maker:
    """A value whose type is ``Callable[..., result]``."""

    result: "_Value | None"


@dataclass(frozen=True, slots=True)
class _Special:
    name: str


_Value = (
    _Module
    | _Instance
    | _ClassObject
    | _Bases
    | _Function
    | _Several
    | _Fixed
    | _Mapping
    | _Context
    | _Maker
    | _Special
)

_NONE = _Special("None")
_SELF = _Special("Self")
_CONTAINERS = (_Several, _Fixed, _Mapping)


@dataclass(frozen=True, slots=True)
class _Meaning:
    value: _Value | None = None
    # The definition the expression names, if it names one.
    target: DefinitionKey | None = None
    # For a method: the class that has it, and the class it was asked of
    # if the object may belong to a class below that one.
    owner: ClassFacts | None = None
    asked_of: ClassFacts | None = None


_UNKNOWN = _Meaning()
# A distinct object: the value depends on itself (``x = x.parent``).
_CIRCULAR = _Meaning()


def find_python_uses(
    files: Mapping[str, PythonFile],
    resolver: Resolver,
    deadline: float | None = None,
) -> FoundUses:
    """Every use of the definitions in ``files``, by those files."""

    names = _Names(
        files,
        resolver,
    )
    definitions = {
        (path, item.qualified_name)
        for path, file in files.items()
        for item in file.syntax.definitions
    }
    found = FoundUses()
    uses: dict[Use, None] = {}

    for path, file in files.items():
        if deadline is not None and time.monotonic() > deadline:
            found.not_reached.add(path)

            continue

        for site in file.sites:
            try:
                uses.update(
                    dict.fromkeys(
                        use
                        for use in _uses_at(names, path, site)
                        if use.target in definitions
                    ),
                )

            except RecursionError:
                found.partly_read.add(path)

    found.uses.extend(uses)
    found.related.update(
        _related(names, definitions),
    )

    return found


PYTHON = Language(
    suffixes=(".py",),
    read=read_python_file,
    find_uses=find_python_uses,
)


def _uses_at(
    names: "_Names",
    path: str,
    site: Site,
) -> Iterator[Use]:
    """The uses that one place in the code stands for."""

    def use(target: DefinitionKey, through: str | None = None) -> Use:
        return Use(
            target,
            path,
            site.line,
            site.end_line,
            site.inside,
            site.kind,
            through,
        )

    meaning = names.meaning(site.term)

    if meaning.target is not None:
        yield use(meaning.target)

    if site.kind == "call" and isinstance(meaning.value, _ClassObject):
        called = meaning.value.of

        yield use((called.path, called.qualified_name))

        constructor = names.class_member(called, "__init__").target

        if constructor is not None:
            yield use(constructor)

    owner = meaning.owner

    if owner is None or meaning.target is None:
        return

    method = meaning.target[1].rpartition(".")[2]

    for base in names.bases(owner):
        if _has_method(base, method):
            yield use(_key(base, method), base.qualified_name)

    if meaning.asked_of is not None:
        for below in names.classes_below(meaning.asked_of):
            if _has_method(below, method):
                yield use(_key(below, method), owner.qualified_name)


def _related(
    names: "_Names",
    definitions: set[DefinitionKey],
) -> dict[DefinitionKey, tuple[DefinitionKey, ...]]:
    """Each method with those it overrides and those that override it."""

    related: dict[DefinitionKey, set[DefinitionKey]] = {}

    for owner in names.classes:
        for base in names.bases(owner):
            for method in owner.members.keys() & base.members.keys():
                pair = (_key(owner, method), _key(base, method))

                if (
                    _has_method(owner, method)
                    and _has_method(base, method)
                    and definitions.issuperset(pair)
                ):
                    related.setdefault(pair[0], set()).add(pair[1])
                    related.setdefault(pair[1], set()).add(pair[0])

    return {key: tuple(sorted(others)) for key, others in related.items()}


def _key(
    owner: ClassFacts,
    method: str,
) -> DefinitionKey:
    return owner.path, f"{owner.qualified_name}.{method}"


def _has_method(
    owner: ClassFacts,
    name: str,
) -> bool:
    """Whether a class has a method that can be an override."""

    member = owner.members.get(name)

    return (
        member is not None
        and any(isinstance(value, FunctionFacts) for value in member.values)
        and name not in _NOT_OVERRIDES
        # ``__name`` belongs to its own class only.
        and (not name.startswith("__") or name.endswith("__"))
    )


class _Names:
    """What the names in the files of one project stand for."""

    def __init__(
        self,
        files: Mapping[str, PythonFile],
        resolver: Resolver,
    ) -> None:
        self._files = files
        self._resolver = resolver
        self.classes = [
            facts for file in files.values() for facts in file.classes
        ]
        self._folders = {
            path[:end]
            for path in files
            for end, letter in enumerate(path)
            if letter == "/"
        }
        self._known: dict[Term, _Meaning] = {}
        self._orders: dict[ClassFacts, tuple[ClassFacts, ...]] = {}
        self._below: dict[ClassFacts, list[ClassFacts]] | None = None
        self._reached: dict[tuple[str, ImportRef], list[str]] = {}
        self._starred: dict[tuple[str, str], _Meaning | None] = {}
        self._readers: dict[type, Callable[..., _Meaning]] = {
            Variable: self._variable,
            Unbound: self._unbound,
            Imported: self._imported,
            Dotted: self._dotted,
            Member: self._member,
            Call: self._call,
            Part: self._part,
            Either: self._either,
            Display: self._display,
            Stated: self._stated,
            Receiver: self._receiver,
            Super: lambda term: _Meaning(_Bases(term.owner)),
            Fixture: self._fixture,
            Nothing: lambda term: _Meaning(_NONE),
            FunctionFacts: lambda term: _Meaning(
                _Function(term),
                (term.path, term.qualified_name),
            ),
            ClassFacts: lambda term: _Meaning(
                _ClassObject(term),
                (term.path, term.qualified_name),
            ),
            Applied: lambda term: _UNKNOWN,
        }

    def meaning(
        self,
        term: Term | None,
    ) -> _Meaning:
        if term is None:
            return _UNKNOWN

        known = self._known.get(term)

        if known is not None:
            return known

        self._known[term] = _CIRCULAR
        found = _CIRCULAR

        try:
            found = self._readers[type(term)](term)

        finally:
            # Also after a RecursionError: work it out again next time.
            if found is _CIRCULAR:
                del self._known[term]

            else:
                self._known[term] = found

        return found

    # --- Classes ---------------------------------------------------------

    def order(
        self,
        owner: ClassFacts,
    ) -> tuple[ClassFacts, ...]:
        """The class and its bases, in the order Python searches them.

        Only classes of the project; those of other packages are left
        out.
        """

        known = self._orders.get(owner)

        if known is not None:
            return known

        # Stands while the bases are worked out, against a circle.
        self._orders[owner] = (owner,)

        try:
            bases = [
                meaning.value.of
                for meaning in map(self.meaning, owner.bases)
                if isinstance(meaning.value, _ClassObject)
            ]
            above = (
                self.order(bases[0])
                if len(bases) == 1
                else _merged_orders(
                    [*(list(self.order(base)) for base in bases), bases],
                )
            )

        except RecursionError:
            del self._orders[owner]

            raise

        found = (owner, *(facts for facts in above if facts is not owner))
        self._orders[owner] = found

        return found

    def bases(
        self,
        owner: ClassFacts,
    ) -> tuple[ClassFacts, ...]:
        """Every class above; none if there are too many to follow."""

        try:
            return self.order(owner)[1:]

        except RecursionError:
            return ()

    def classes_below(
        self,
        owner: ClassFacts,
    ) -> Sequence[ClassFacts]:
        if self._below is None:
            below: dict[ClassFacts, list[ClassFacts]] = {}

            for facts in self.classes:
                for base in self.bases(facts):
                    below.setdefault(base, []).append(facts)

            self._below = below

        return self._below.get(owner, ())

    def class_member(
        self,
        owner: ClassFacts,
        name: str,
        *,
        skip_own: bool = False,
        on_instance: bool = False,
        exact: bool = True,
    ) -> _Meaning:
        """``name`` of a class, its instance, or its bases only."""

        stated_only = False

        for facts in self.order(owner)[1 if skip_own else 0 :]:
            member = facts.members.get(name)

            if member is None:
                continue

            first = member.values[0] if member.values else None

            if isinstance(first, FunctionFacts):
                if stated_only:
                    return _UNKNOWN

                return _Meaning(
                    self._method_value(member, first, owner, on_instance),
                    (first.path, first.qualified_name),
                    owner=facts if _has_method(facts, name) else None,
                    asked_of=None if exact or skip_own else owner,
                )

            if stated_only and not _stated(member.values):
                continue

            meaning = self.meaning(member)

            if meaning.value is not None or meaning.target != member.key:
                return _Meaning(
                    _with_self(meaning.value, owner),
                    meaning.target,
                )

            # Not known here: a base may state the type of this field.
            stated_only = True

        return _UNKNOWN

    def _method_value(
        self,
        member: Variable,
        facts: FunctionFacts,
        owner: ClassFacts,
        on_instance: bool,
    ) -> _Value | None:
        if any(not isinstance(item, FunctionFacts) for item in member.values):
            # Something else is assigned over the method.
            return None

        if facts.is_property:
            return self._returned(facts, owner) if on_instance else None

        return _Function(facts, owner)

    def _special_method(
        self,
        value: _Value | None,
        *names: str,
    ) -> _Value | None:
        """What ``x[...]``, ``with x`` or ``for ... in x`` gives."""

        if isinstance(value, _Instance):
            for name in names:
                method = self.class_member(value.of, name).value

                if isinstance(method, _Function):
                    return self._returned(method.facts, value.of)

        return None

    # --- Names and imports -----------------------------------------------

    def _variable(
        self,
        term: Variable,
    ) -> _Meaning:
        values = [
            value for value in term.values if not isinstance(value, Nothing)
        ]

        if values and all(
            isinstance(value, (FunctionFacts, ClassFacts, Imported))
            for value in values
        ):
            meanings = {self.meaning(value) for value in values}

            if len(meanings) == 1:
                return self._own(meanings.pop())

            if len({meaning.target for meaning in meanings}) > 1:
                return _UNKNOWN

            # The same name defined twice, say under an ``if``.
            return self._own(self.meaning(values[0]))

        return _Meaning(self._agreed(term, values), term.key)

    @staticmethod
    def _own(
        meaning: _Meaning,
    ) -> _Meaning:
        return _UNKNOWN if meaning is _CIRCULAR else meaning

    def _agreed(
        self,
        term: Variable,
        values: Sequence[Term | None],
    ) -> _Value | None:
        """The one type of all that is put in a variable, else None."""

        stated = _stated(values)

        if stated:
            return self._as_stated(stated, values)

        result: _Value | None = _NONE
        circular = []

        for value in values:
            meaning = self.meaning(value)

            if meaning is _CIRCULAR:
                circular.append(value)

            else:
                result = _merged(result, meaning.value)

        if not circular or result is None:
            return result

        if result is _NONE:
            return None

        # ``x = x.parent``: right only if that gives the same type again.
        self._known[term] = _Meaning(result, term.key)

        for value in circular:
            result = _merged(result, self.meaning(value).value)

        return result

    def _as_stated(
        self,
        stated: Sequence[Stated],
        values: Sequence[Term | None],
    ) -> _Value | None:
        """The stated type, unless a different one is assigned too."""

        result: _Value | None = _NONE

        for item in stated:
            result = _merged(result, self.meaning(item).value)

        if result is None or result is _NONE:
            return result

        for value in values:
            other = self.meaning(value).value

            if other is None or _merged(result, other) is not None:
                continue

            if isinstance(other, _CONTAINERS) and isinstance(
                result,
                _CONTAINERS,
            ):
                continue

            if (
                isinstance(other, _Instance)
                and isinstance(result, _Instance)
                and result.of in self.order(other.of)
            ):
                continue

            return None

        return result

    def _unbound(
        self,
        term: Unbound,
    ) -> _Meaning:
        return self._from_star(term.path, term.name) or _UNKNOWN

    def _imported(
        self,
        term: Imported,
    ) -> _Meaning:
        ref = term.ref
        targets = self._targets(term.path, ref)

        if ref.name is None:
            if len(targets) != 1:
                return _UNKNOWN

            location = _location(targets[0])

            if ref.alias is None:
                # ``import a.b`` binds ``a``.
                for _ in range(ref.module.count(".")):
                    location = location.rpartition("/")[0]

            return _Meaning(_Module(location))

        found = {
            meaning
            for meaning in (
                self._from_target(term.path, ref, ref.name, target)
                for target in targets
            )
            if meaning is not None
        }

        return found.pop() if len(found) == 1 else _UNKNOWN

    def _targets(
        self,
        path: str,
        ref: ImportRef,
    ) -> list[str]:
        """The files that one import reaches."""

        known = self._reached.get((path, ref))

        if known is None:
            resolved = self._resolver.resolve(
                FileSyntax(path, "python", (), (ref,), ()),
            )
            known = sorted({edge.target for edge in resolved.edges})
            self._reached[path, ref] = known

        return known

    def _from_target(
        self,
        path: str,
        ref: ImportRef,
        name: str,
        target: str,
    ) -> _Meaning | None:
        location = _location(target)

        if not _is_submodule(path, ref, name, location):
            return self._look_up(target, name)

        # A package may give the name of a submodule to something in it.
        package = f"{location.rpartition('/')[0]}/__init__.py".lstrip("/")

        if package != path:
            meaning = self._look_up(package, name)

            if meaning is not None and meaning != _UNKNOWN:
                return meaning

        return _Meaning(_Module(location))

    def _look_up(
        self,
        path: str,
        name: str,
    ) -> _Meaning | None:
        """A name at the top of a file; None if the file has no such name."""

        file = self._files.get(path)

        if file is None:
            return None

        variable = file.names.get(name)

        if variable is not None:
            return self._own(self.meaning(variable))

        return self._from_star(path, name)

    def _from_star(
        self,
        path: str,
        name: str,
    ) -> _Meaning | None:
        """A name that ``from x import *`` may have brought."""

        file = self._files.get(path)

        if file is None or not file.star_imports or name.startswith("_"):
            return None

        if (path, name) not in self._starred:
            self._starred[path, name] = self._search_stars(path, name)

        return self._starred[path, name]

    def _search_stars(
        self,
        path: str,
        name: str,
    ) -> _Meaning | None:
        """Look through each file once: they may import each other."""

        seen = {path}
        waiting = [path]
        found: set[_Meaning] = set()

        while waiting:
            path = waiting.pop()

            for ref in self._files[path].star_imports:
                for target in self._targets(path, ref):
                    if target in seen or target not in self._files:
                        continue

                    seen.add(target)
                    variable = self._files[target].names.get(name)

                    if variable is None:
                        waiting.append(target)

                    else:
                        found.add(self._own(self.meaning(variable)))

        if not found:
            return None

        return found.pop() if len(found) == 1 else _UNKNOWN

    def _dotted(
        self,
        term: Dotted,
    ) -> _Meaning:
        parts = term.name.split(".")

        for count in range(len(parts) - 1, 0, -1):
            # An alias makes the import stand for the whole module.
            ref = ImportRef(".".join(parts[:count]), 0, None, "x", 1, 1)
            meaning = self._imported(Imported(term.path, ref))

            if meaning == _UNKNOWN:
                continue

            for name in parts[count:]:
                meaning = self._member_of(meaning.value, name)

            return meaning

        return _UNKNOWN

    def _fixture(
        self,
        term: Fixture,
    ) -> _Meaning:
        """The nearest fixture: the class, the file, then conftest.py."""

        path = term.asked_by.path
        places = [
            facts.members
            for owner in term.owners
            for facts in self.order(owner)
        ]

        if path in self._files:
            places.append(self._files[path].names)

        folder = path

        while folder:
            folder = folder.rpartition("/")[0]
            conftest = f"{folder}/conftest.py".lstrip("/")

            if conftest != path and conftest in self._files:
                places.append(self._files[conftest].names)

        for names in places:
            facts = self._fixture_in(names, term.name)

            # A fixture may ask for the one it replaces.
            if facts is not None and facts is not term.asked_by:
                return _Meaning(target=(facts.path, facts.qualified_name))

        return _UNKNOWN

    def _fixture_in(
        self,
        names: Mapping[str, Variable],
        name: str,
    ) -> FunctionFacts | None:
        variable = names.get(name)
        candidates: list[Term | None] = []

        if variable is not None:
            value = self.meaning(variable).value

            if isinstance(value, _Function):
                candidates.append(value.facts)

        # ``@pytest.fixture(name="x")`` has another name in the file.
        candidates.extend(
            value for item in names.values() for value in item.values
        )

        for candidate in candidates:
            if (
                isinstance(candidate, FunctionFacts)
                and candidate.fixture_name == name
            ):
                return candidate

        return None

    # --- Expressions -----------------------------------------------------

    def _member(
        self,
        term: Member,
    ) -> _Meaning:
        owner = self.meaning(term.owner)

        if owner is _CIRCULAR:
            return _CIRCULAR

        return self._member_of(owner.value, term.name)

    def _member_of(
        self,
        value: _Value | None,
        name: str,
    ) -> _Meaning:
        if isinstance(value, _Instance):
            if name == "__class__":
                return _Meaning(_ClassObject(value.of, exact=False))

            return self.class_member(
                value.of,
                name,
                on_instance=True,
                exact=False,
            )

        if isinstance(value, _ClassObject):
            return self.class_member(value.of, name, exact=value.exact)

        if isinstance(value, _Bases):
            return self.class_member(
                value.of,
                name,
                skip_own=True,
                on_instance=True,
            )

        if isinstance(value, _Module):
            return self._module_member(value.location, name)

        return _UNKNOWN

    def _module_member(
        self,
        location: str,
        name: str,
    ) -> _Meaning:
        for path in (f"{location}/__init__.py", f"{location}.py"):
            meaning = self._look_up(path, name)

            if meaning is not None:
                return meaning

        inner = f"{location}/{name}"

        if f"{inner}.py" in self._files or inner in self._folders:
            return _Meaning(_Module(inner))

        return _UNKNOWN

    def _call(
        self,
        term: Call,
    ) -> _Meaning:
        function = self.meaning(term.function)

        if function is _CIRCULAR:
            return _CIRCULAR

        value = function.value

        if isinstance(value, _ClassObject):
            return _Meaning(_Instance(value.of))

        if isinstance(value, _Function):
            return _Meaning(self._returned(value.facts, value.receiver))

        if isinstance(value, _Maker):
            return _Meaning(value.result)

        if isinstance(term.function, Member):
            owner = self.meaning(term.function.owner).value

            return _Meaning(_container_method(owner, term.function.name))

        if isinstance(term.function, Unbound) and function == _UNKNOWN:
            return _Meaning(self._builtin(term.function.name, term.arguments))

        return _UNKNOWN

    def _builtin(
        self,
        name: str,
        arguments: Sequence[Term | None],
    ) -> _Value | None:
        if name == "zip":
            return _Several(
                _Fixed(tuple(self._element(item) for item in arguments)),
            )

        if len(arguments) == 0:
            return None

        if name == "type" and len(arguments) == 1:
            value = self.meaning(arguments[0]).value

            return (
                _ClassObject(value.of, exact=False)
                if isinstance(value, _Instance)
                else None
            )

        if name in _SAME_ITEMS:
            return _Several(self._element(arguments[0]))

        if name == "enumerate":
            return _Several(_Fixed((None, self._element(arguments[0]))))

        if name in _ONE_ITEM and len(arguments) == 1:
            return self._element(arguments[0])

        return None

    def _returned(
        self,
        facts: FunctionFacts,
        receiver: ClassFacts | None,
    ) -> _Value | None:
        """What calling a function gives, by its return annotation."""

        result: _Value | None = _NONE

        for annotation in facts.returns:
            result = _merged(result, self._type(annotation))

        if result is _NONE:
            return None

        if facts.is_context_manager and isinstance(result, _Several):
            result = _Context(result.item)

        return result if receiver is None else _with_self(result, receiver)

    def _part(
        self,
        term: Part,
    ) -> _Meaning:
        whole = self.meaning(term.whole)

        if whole is _CIRCULAR:
            return _CIRCULAR

        value = whole.value

        if term.how == "element":
            return _Meaning(self._element(term.whole))

        if term.how == "entered":
            return _Meaning(
                value.entered
                if isinstance(value, _Context)
                else self._special_method(value, "__enter__", "__aenter__"),
            )

        if term.how == "raised":
            return _Meaning(
                _Instance(value.of)
                if isinstance(value, _ClassObject)
                else None,
            )

        if term.how == "slice":
            return _Meaning(value if isinstance(value, _Several) else None)

        return _Meaning(self._item(value, term.index))

    def _item(
        self,
        value: _Value | None,
        index: int | None,
    ) -> _Value | None:
        if isinstance(value, (_Several, _Mapping)):
            return value.item

        if isinstance(value, _Fixed):
            if index is None:
                return _all_merged(value.items)

            in_range = -len(value.items) <= index < len(value.items)

            return value.items[index] if in_range else None

        return self._special_method(value, "__getitem__")

    def _element(
        self,
        term: Term | None,
    ) -> _Value | None:
        """What a loop over this gives each time."""

        value = self.meaning(term).value

        if isinstance(value, _Mapping):
            return value.key

        if isinstance(value, _Fixed):
            return _all_merged(value.items)

        if isinstance(value, _Instance):
            value = self._special_method(value, "__iter__", "__aiter__")

        return value.item if isinstance(value, _Several) else None

    def _either(
        self,
        term: Either,
    ) -> _Meaning:
        meanings = [self.meaning(choice) for choice in term.choices]
        known = [item.value for item in meanings if item is not _CIRCULAR]

        return _Meaning(_all_merged(known)) if known else _CIRCULAR

    def _display(
        self,
        term: Display,
    ) -> _Meaning:
        values = tuple(self.meaning(item).value for item in term.items)

        if term.kind == "tuple":
            return _Meaning(_Fixed(values))

        if term.kind == "dict":
            return _Meaning(_Mapping(None, _all_merged(values)))

        return _Meaning(_Several(_all_merged(values)))

    def _receiver(
        self,
        term: Receiver,
    ) -> _Meaning:
        return _Meaning(
            _ClassObject(term.owner, exact=False)
            if term.is_class
            else _Instance(term.owner),
        )

    # --- Annotations -----------------------------------------------------

    def _stated(
        self,
        term: Stated,
    ) -> _Meaning:
        return _Meaning(self._type(term.annotation))

    def _type(
        self,
        term: Term | None,
    ) -> _Value | None:
        """What a value is if this annotation is its type."""

        if isinstance(term, Nothing):
            return _NONE

        if isinstance(term, Either):
            return _all_merged([self._type(item) for item in term.choices])

        if isinstance(term, Applied):
            return self._applied(term)

        meaning = self.meaning(term)

        if isinstance(meaning.value, _ClassObject):
            return _Instance(meaning.value.of)

        if meaning.target is None and _outside_name(term) == "Self":
            return _SELF

        return None

    def _applied(
        self,
        term: Applied,
    ) -> _Value | None:
        base = self.meaning(term.base)

        if isinstance(base.value, _ClassObject):
            return _Instance(base.value.of)

        name = _outside_name(term.base)
        types = [self._type(item) for item in term.arguments]

        if base.target is not None or not types:
            return None

        if name in _WRAPPERS:
            return types[0]

        if name == "Union":
            return _all_merged(types)

        if name in _SEVERAL:
            return _Several(types[0])

        if name in _MAPPINGS:
            return _Mapping(types[0], types[-1])

        if name in {"tuple", "Tuple"}:
            # ``...`` is the only argument without a term.
            if len(types) == 2 and term.arguments[1] is None:
                return _Several(types[0])

            return _Fixed(tuple(types))

        if name in {"type", "Type"}:
            return (
                _ClassObject(types[0].of, exact=False)
                if isinstance(types[0], _Instance)
                else None
            )

        if name == "Callable":
            return _Maker(types[-1])

        if name in {"Awaitable", "Coroutine"}:
            return types[-1]

        return _Context(types[0]) if name in _CONTEXTS else None


def _stated(
    values: Iterable[Term | None],
) -> list[Stated]:
    return [value for value in values if isinstance(value, Stated)]


def _merged(
    one: _Value | None,
    other: _Value | None,
) -> _Value | None:
    """The type of a value that is one or the other; None if unsure.

    ``None`` as a value of the program does not count: ``X | None`` is X.
    """

    if one is _NONE or one == other:
        return other

    if other is _NONE:
        return one

    if isinstance(one, _Several) and isinstance(other, _Several):
        return _Several(_merged(one.item, other.item))

    if isinstance(one, _Mapping) and isinstance(other, _Mapping):
        return _Mapping(
            _merged(one.key, other.key),
            _merged(one.item, other.item),
        )

    return None


def _all_merged(
    values: Iterable[_Value | None],
) -> _Value | None:
    result: _Value | None = _NONE

    for value in values:
        result = _merged(result, value)

    return result


def _with_self(
    value: _Value | None,
    receiver: ClassFacts,
) -> _Value | None:
    """Put the class in the place of ``Self``."""

    if value is _SELF:
        return _Instance(receiver)

    if isinstance(value, _Several):
        return _Several(_with_self(value.item, receiver))

    if isinstance(value, _Context):
        return _Context(_with_self(value.entered, receiver))

    return value


def _container_method(
    owner: _Value | None,
    name: str,
) -> _Value | None:
    """What a method of a list or dict gives."""

    if isinstance(owner, _Mapping):
        if name in {"get", "pop", "setdefault"}:
            return owner.item

        if name == "values":
            return _Several(owner.item)

        if name == "keys":
            return _Several(owner.key)

        if name == "items":
            return _Several(_Fixed((owner.key, owner.item)))

    if isinstance(owner, _Several) and name in {"pop", "popleft"}:
        return owner.item

    return owner if name == "copy" and isinstance(owner, _CONTAINERS) else None


def _outside_name(
    term: Term | None,
) -> str | None:
    """The original name of a builtin or something from a package."""

    if isinstance(term, Variable) and len(term.values) == 1:
        term = term.values[0]

    if isinstance(term, Imported):
        return term.ref.name

    return term.name if isinstance(term, (Unbound, Member)) else None


def _location(
    path: str,
) -> str:
    return path.removesuffix(".py").removesuffix("/__init__")


def _is_submodule(
    path: str,
    ref: ImportRef,
    name: str,
    location: str,
) -> bool:
    """Whether ``from a import name`` reached the file a/name.py itself."""

    parts = [*(ref.module.split(".") if ref.module else ()), name]

    if ref.level:
        return location.split("/") == [
            *path.split("/")[: -ref.level],
            *parts,
        ]

    return location.split("/")[-len(parts) :] == parts


def _merged_orders(
    orders: list[list[ClassFacts]],
) -> Sequence[ClassFacts]:
    """Python's own rule (C3) for the order of several base classes."""

    result: list[ClassFacts] = []
    orders = [list(order) for order in orders if order]

    while orders:
        # The first head that no other list still has further down. An
        # order Python would refuse just takes the first.
        head = next(
            (
                order[0]
                for order in orders
                if not any(order[0] in other[1:] for other in orders)
            ),
            orders[0][0],
        )
        result.append(head)
        orders = [
            rest
            for rest in (
                [item for item in order if item is not head]
                for order in orders
            )
            if rest
        ]

    return result
