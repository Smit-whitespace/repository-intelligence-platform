"""The bases and members of Python classes, and what methods give.

Two layers of ``python_names.Names``. Standard library only.
"""

from collections.abc import Hashable, Iterable, Mapping, Sequence
from dataclasses import dataclass

from app.graph.python_nodes import PLAIN_METACLASSES
from app.graph.python_terms import (
    Call,
    ClassFacts,
    FunctionFacts,
    Imported,
    Member,
    Nothing,
    PythonFile,
    Receiver,
    Stated,
    Super,
    Term,
    Unbound,
    Variable,
    is_private,
)
from app.graph.python_types import Types, outside_name
from app.graph.python_values import (
    CIRCULAR,
    UNKNOWN,
    Bases,
    ClassObject,
    Function,
    Instance,
    Maker,
    Meaning,
    Module,
    Value,
    loosened,
    with_self,
)
from app.graph.resolver import Resolver

# Each class has its own: calling one says nothing about the others.
_NOT_OVERRIDES = frozenset(
    {"__init__", "__init_subclass__", "__new__", "__post_init__"},
)

# Bases with no methods that could hide one of the project.
_EMPTY_BASES = frozenset({"ABC", "Generic", "Protocol", "object"})


@dataclass(frozen=True, slots=True)
class _Outside:
    """A base class that is not in the project, or not known."""

    name: Hashable


_Ancestor = ClassFacts | _Outside


class Classes(Types):
    """Every class with those above it."""

    def __init__(
        self,
        files: Mapping[str, PythonFile],
        resolver: Resolver,
    ) -> None:
        super().__init__(files, resolver)
        self.classes = [
            facts for file in files.values() for facts in file.classes
        ]
        self._orders: dict[ClassFacts, tuple[_Ancestor, ...]] = {}

    def order(
        self,
        owner: ClassFacts,
    ) -> tuple[_Ancestor, ...]:
        """The class and its bases, in the order Python searches them."""

        known = self._orders.get(owner)

        if known is not None:
            return known

        # Stands while the bases are worked out, against a circle.
        self._orders[owner] = (owner,)

        try:
            bases = [
                base for base in map(self._base, owner.bases) if base
            ]
            orders = [
                self.order(base) if isinstance(base, ClassFacts) else (base,)
                for base in bases
            ]
            above = (
                orders[0]
                if len(orders) == 1
                else _merged_orders([*orders, bases])
            )

        except RecursionError:
            del self._orders[owner]

            raise

        found = (owner, *(facts for facts in above if facts is not owner))
        self._orders[owner] = found

        return found

    def _base(
        self,
        term: Term | None,
    ) -> _Ancestor | None:
        value = self.meaning(term).value

        if isinstance(value, ClassObject):
            return value.of

        if outside_name(term) in _EMPTY_BASES:
            return None

        return _Outside(_outside_key(term))

    def direct_bases(
        self,
        owner: ClassFacts,
    ) -> list[ClassFacts]:
        return [
            base
            for base in map(self._base, owner.bases)
            if isinstance(base, ClassFacts)
        ]

    def _makes_its_own(
        self,
        owner: ClassFacts,
    ) -> bool:
        """Whether calling a class surely gives an object of that class.

        A base class of another package is taken to do so.
        """

        return not owner.is_remade and not any(
            "__new__" in facts.members
            or not all(map(self._is_plain_metaclass, facts.metaclasses))
            for facts in self.order(owner)
            if isinstance(facts, ClassFacts)
        )

    def _is_plain_metaclass(
        self,
        term: Term | None,
    ) -> bool:
        """Whether a metaclass surely has no ``__call__`` of its own."""

        value = self.meaning(term).value

        if not isinstance(value, ClassObject):
            return outside_name(term) in PLAIN_METACLASSES

        return not any(
            "__call__" in facts.members
            or not all(
                isinstance(self._base(base), ClassFacts)
                or outside_name(base) in PLAIN_METACLASSES
                for base in facts.bases
            )
            for facts in self.order(value.of)
            if isinstance(facts, ClassFacts)
        )


class Members(Classes):
    """The members of classes, and what a call gives."""

    def __init__(
        self,
        files: Mapping[str, PythonFile],
        resolver: Resolver,
    ) -> None:
        super().__init__(files, resolver)
        # What a call of each function gives, before ``Self`` is known.
        self._results: dict[FunctionFacts, Value | None] = {}
        self._readers.update(
            {
                Member: self._member,
                Receiver: self._receiver,
                Super: lambda term: Meaning(Bases(term.owner)),
            },
        )

    def class_member(
        self,
        owner: ClassFacts,
        name: str,
        *,
        skip_own: bool = False,
        on_instance: bool = False,
        exact: bool = True,
    ) -> Meaning:
        """``name`` of a class, its instance, or its bases only."""

        stated_only = False
        order = self.order(owner)[1 if skip_own else 0 :]

        for position, facts in enumerate(order, start=1):
            if isinstance(facts, _Outside):
                # It may have this name, before the classes after it.
                return UNKNOWN

            member = facts.members.get(name)

            if member is None:
                if name == "__init__" and facts.has_made_init:
                    return UNKNOWN

                continue

            first = member.values[0] if member.values else None

            if isinstance(first, FunctionFacts):
                if stated_only or is_replaced(member):
                    return UNKNOWN

                return Meaning(
                    self._method_value(member, first, owner, on_instance),
                    (first.path, first.qualified_name),
                    owner=facts if has_method(facts, name) else None,
                    asked_of=None if exact or skip_own else owner,
                )

            if (
                stated_only and not stated_in(member.values)
            ) or _goes_to_setter(member, order[position:]):
                continue

            meaning = self.meaning(member)

            if meaning.value is not None or meaning.target != member.key:
                value = with_self(meaning.value, owner)

                return Meaning(
                    value if exact and _is_class(first) else loosened(value),
                    meaning.target,
                )

            # Not known here: a base may state the type of this field.
            stated_only = True

        return UNKNOWN

    def _method_value(
        self,
        member: Variable,
        facts: FunctionFacts,
        owner: ClassFacts,
        on_instance: bool,
    ) -> Value | None:
        functions = [
            value
            for value in member.values
            # What is put in a property goes to its setter.
            if isinstance(value, FunctionFacts) or not _has_setter(facts)
        ]

        if not self._agree(functions):
            return None

        if facts.is_property:
            return self._returned(facts, owner) if on_instance else None

        return Function(facts, owner)

    def _agree(
        self,
        values: Sequence[Term | None],
    ) -> bool:
        """Whether functions of one name can stand for each other."""

        first = values[0]

        return isinstance(first, FunctionFacts) and all(
            isinstance(other, FunctionFacts)
            and other.is_property == first.is_property
            and self._result(other) == self._result(first)
            for other in values[1:]
        )

    def _special_method(
        self,
        value: Value | None,
        *names: str,
    ) -> Value | None:
        """What ``x[...]``, ``with x`` or ``for ... in x`` gives."""

        if isinstance(value, Instance):
            for name in names:
                method = self.class_member(value.of, name).value

                if isinstance(method, Function):
                    return self._returned(method.facts, value.of)

        return None

    def _member(
        self,
        term: Member,
    ) -> Meaning:
        owner = self.meaning(term.owner)

        if owner is CIRCULAR:
            return CIRCULAR

        if is_private(term.name) and not isinstance(owner.value, Module):
            return self._private_member(owner.value, term)

        return self._member_of(owner.value, term.name)

    def _private_member(
        self,
        value: Value | None,
        term: Member,
    ) -> Meaning:
        """``x.__name``: only what the class around it calls that."""

        owner = term.private_to

        if (
            owner is None
            or term.name not in owner.members
            or not isinstance(value, (Instance, ClassObject))
            or owner not in self.order(value.of)
        ):
            return UNKNOWN

        return self.class_member(
            owner,
            term.name,
            on_instance=isinstance(value, Instance),
        )

    def _member_of(
        self,
        value: Value | None,
        name: str,
    ) -> Meaning:
        if isinstance(value, Instance):
            if name == "__class__":
                return Meaning(ClassObject(value.of, exact=False))

            return self.class_member(
                value.of,
                name,
                on_instance=True,
                exact=value.exact,
            )

        if isinstance(value, ClassObject):
            return self.class_member(value.of, name, exact=value.exact)

        if isinstance(value, Bases):
            return self.class_member(
                value.of,
                name,
                skip_own=True,
                on_instance=True,
            )

        if isinstance(value, Module):
            return self._module_member(value.location, name)

        return UNKNOWN

    def _receiver(
        self,
        term: Receiver,
    ) -> Meaning:
        return Meaning(
            ClassObject(term.owner, exact=False)
            if term.is_class
            else Instance(term.owner),
        )

    def _called(
        self,
        value: Value | None,
    ) -> Value | None:
        """What calling a value gives."""

        if isinstance(value, ClassObject):
            return Instance(
                value.of,
                exact=value.exact
                and value.by_name
                and self._makes_its_own(value.of),
            )

        if isinstance(value, Function):
            return self._returned(value.facts, value.receiver)

        if isinstance(value, Maker):
            return value.result

        return self._special_method(value, "__call__")

    def _returned(
        self,
        facts: FunctionFacts,
        receiver: ClassFacts | None,
    ) -> Value | None:
        result = self._result(facts)

        return result if receiver is None else with_self(result, receiver)

    def _result(
        self,
        facts: FunctionFacts,
    ) -> Value | None:
        """What calling a function gives, ``Self`` not yet replaced."""

        if facts in self._results:
            return self._results[facts]

        # Stands meanwhile, for a function that decorates itself.
        self._results[facts] = None

        try:
            result = self._decorated_result(facts)

        except RecursionError:
            del self._results[facts]

            raise

        self._results[facts] = result

        return result

    def _decorated_result(
        self,
        facts: FunctionFacts,
    ) -> Value | None:
        """By the outermost decorator that may change the function."""

        for decorator in facts.decorators:
            if not self.keeps(decorator):
                made = self._called(self.meaning(decorator).value)

                return self._called(made)

        return self._annotated_result(facts)


def has_method(
    owner: ClassFacts,
    name: str,
) -> bool:
    """Whether a class has a method that can be an override."""

    member = owner.members.get(name)

    return (
        member is not None
        and any(isinstance(value, FunctionFacts) for value in member.values)
        and name not in _NOT_OVERRIDES
        and not is_private(name)
    )


def is_replaced(
    variable: Variable,
) -> bool:
    """Whether something else is assigned over a function or class.

    ``f = wrapped(f)`` still leads to the function.
    """

    others = [
        value
        for value in variable.values
        if not isinstance(value, (FunctionFacts, ClassFacts, Nothing))
    ]
    first = variable.values[0] if variable.values else None

    if _has_setter(first):
        # What is put in a property goes to its setter.
        return False

    return any(
        isinstance(value, (FunctionFacts, ClassFacts))
        for value in variable.values
    ) and not all(_wraps(value, variable) for value in others)


def _is_class(
    value: Term | None,
) -> bool:
    """Whether a member is a class written in the body of its class.

    Any other field may be given another object from anywhere.
    """

    return isinstance(value, ClassFacts)


def _has_setter(
    value: Term | None,
) -> bool:
    """Whether this is a property, so that nothing can take its place."""

    return (
        isinstance(value, FunctionFacts)
        and value.is_property
        and not value.is_cached
    )


def _goes_to_setter(
    variable: Variable,
    above: Iterable[_Ancestor],
) -> bool:
    """Whether ``self.name = x`` is for a property of a class above."""

    if variable.key is not None:
        return False

    for facts in above:
        if isinstance(facts, _Outside):
            return False

        member = facts.members.get(variable.name)

        # Without a key it is only put on ``self`` there as well.
        if member is not None and member.key is not None:
            return bool(member.values) and _has_setter(member.values[0])

    return False


def _wraps(
    value: Term | None,
    variable: Variable,
) -> bool:
    return isinstance(value, Call) and any(
        item is variable or _wraps(item, variable) for item in value.arguments
    )


def stated_in(
    values: Iterable[Term | None],
) -> list[Stated]:
    return [value for value in values if isinstance(value, Stated)]


def _outside_key(
    term: Term | None,
) -> Hashable:
    """Equal for two mentions of one class of another package."""

    if isinstance(term, Variable) and len(term.values) == 1:
        term = term.values[0]

    if isinstance(term, Member):
        return _outside_key(term.owner), term.name

    if isinstance(term, Imported):
        ref = term.ref

        return ref.module if ref.name is None else (ref.module, ref.name)

    # Nothing else can be told apart: each stands for itself.
    return term.name if isinstance(term, Unbound) else object()


def _merged_orders(
    given: Sequence[Sequence[_Ancestor]],
) -> Sequence[_Ancestor]:
    """Python's own rule (C3) for the order of several base classes."""

    result: list[_Ancestor] = []
    orders = [list(order) for order in given if order]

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
                [item for item in order if item != head]
                for order in orders
            )
            if rest
        ]

    return result
