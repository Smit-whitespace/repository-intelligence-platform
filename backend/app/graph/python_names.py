"""What any name or expression in the files of a project stands for.

``Names`` joins what ``python_walk`` read of each file. It is cut into
layers that each know more: imports, types, classes, their members,
variables, expressions. Standard library only.
"""

from collections.abc import Mapping, Sequence

from app.graph.python_classes import Members, is_replaced, stated_in
from app.graph.python_terms import (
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
    Stated,
    Term,
    Unbound,
    Variable,
)
from app.graph.python_values import (
    CIRCULAR,
    CONTAINERS,
    NONE,
    UNKNOWN,
    ClassObject,
    Context,
    Fixed,
    Function,
    Instance,
    Keyed,
    Meaning,
    Several,
    Value,
    all_merged,
    container_method,
    loosened,
    merged,
)
from app.graph.resolver import Resolver
from app.graph.syntax import ImportRef

_SAME_ITEMS = frozenset(
    {"frozenset", "iter", "list", "reversed", "set", "sorted", "tuple"},
)

_ONE_ITEM = frozenset({"max", "min", "next"})


class Variables(Members):
    """Variables, by all that is put in them, and test fixtures."""

    def __init__(
        self,
        files: Mapping[str, PythonFile],
        resolver: Resolver,
    ) -> None:
        super().__init__(files, resolver)
        # By the id of a class's or file's names: its fixtures.
        self._fixtures: dict[int, dict[str, FunctionFacts]] = {}
        self._readers.update(
            {
                Variable: self._variable,
                Dotted: self._dotted,
                Fixture: self._fixture,
            },
        )

    def _variable(
        self,
        term: Variable,
    ) -> Meaning:
        values = [
            value for value in term.values if not isinstance(value, Nothing)
        ]

        if self._star_may_replace(term, values):
            return UNKNOWN

        if values and all(
            isinstance(value, (FunctionFacts, ClassFacts, Imported))
            for value in values
        ):
            meanings = {self.meaning(value) for value in values}

            if len(meanings) == 1:
                return self._own(meanings.pop())

            if len({meaning.target for meaning in meanings}) > 1:
                return UNKNOWN

            # The same name defined twice, say under an ``if``.
            return (
                self.meaning(values[0])
                if self._agree(values)
                else Meaning(target=self.meaning(values[0]).target)
            )

        if is_replaced(term):
            return UNKNOWN

        value = self._agreed(term, values)

        # Only a local variable is given nothing from another place.
        return Meaning(
            value if term.key is None else loosened(value),
            term.key,
        )

    def _agreed(
        self,
        term: Variable,
        values: Sequence[Term | None],
    ) -> Value | None:
        """The one type of all that is put in a variable, else None."""

        stated = stated_in(values)

        if stated:
            return self._as_stated(stated, values)

        result: Value | None = NONE
        circular = []

        for value in values:
            meaning = self.meaning(value)

            if meaning is CIRCULAR:
                circular.append(value)

            else:
                result = merged(result, meaning.value)

        if not circular or result is None:
            return result

        if result is NONE:
            return None

        # ``x = x.parent``: right only if that gives the same type again.
        self._known[term] = Meaning(result, term.key)

        for value in circular:
            result = merged(result, self.meaning(value).value)

        return result

    def _as_stated(
        self,
        stated: Sequence[Stated],
        values: Sequence[Term | None],
    ) -> Value | None:
        """The stated type, unless a different one is assigned too."""

        result: Value | None = NONE

        for item in stated:
            result = merged(result, self.meaning(item).value)

        if result is None or result is NONE:
            return result

        for value in values:
            other = self.meaning(value).value

            if other is None or merged(result, other) is not None:
                continue

            if isinstance(other, CONTAINERS) and isinstance(
                result,
                CONTAINERS,
            ):
                continue

            if (
                isinstance(other, Instance)
                and isinstance(result, Instance)
                and result.of in self.order(other.of)
            ):
                continue

            return None

        return result

    def _dotted(
        self,
        term: Dotted,
    ) -> Meaning:
        parts = term.name.split(".")

        for count in range(len(parts) - 1, 0, -1):
            # An alias makes the import stand for the whole module.
            ref = ImportRef(".".join(parts[:count]), 0, None, "x", 1, 1)
            meaning = self._imported(Imported(term.path, ref))

            if meaning == UNKNOWN:
                continue

            for name in parts[count:]:
                meaning = self._member_of(meaning.value, name)

            return meaning

        return UNKNOWN

    def _fixture(
        self,
        term: Fixture,
    ) -> Meaning:
        """The nearest fixture: the class, the file, then conftest.py."""

        path = term.path
        places = [
            facts.members
            for owner in term.owners
            for facts in self.order(owner)
            if isinstance(facts, ClassFacts)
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
                return Meaning(target=(facts.path, facts.qualified_name))

        return UNKNOWN

    def _fixture_in(
        self,
        names: Mapping[str, Variable],
        name: str,
    ) -> FunctionFacts | None:
        variable = names.get(name)

        if variable is not None:
            value = self.meaning(variable).value

            if (
                isinstance(value, Function)
                and value.facts.fixture_name == name
            ):
                return value.facts

        fixtures = self._fixtures.get(id(names))

        if fixtures is None:
            # ``@pytest.fixture(name="x")`` has another name in the file.
            fixtures = {}

            for item in names.values():
                for facts in item.values:
                    if isinstance(facts, FunctionFacts) and facts.fixture_name:
                        fixtures.setdefault(facts.fixture_name, facts)

            self._fixtures[id(names)] = fixtures

        return fixtures.get(name)


class Names(Variables):
    """What the names in the files of one project stand for."""

    def __init__(
        self,
        files: Mapping[str, PythonFile],
        resolver: Resolver,
    ) -> None:
        super().__init__(files, resolver)
        self._readers.update(
            {
                Call: self._call,
                Part: self._part,
                Either: self._either,
                Display: self._display,
            },
        )

    def _call(
        self,
        term: Call,
    ) -> Meaning:
        function = self.meaning(term.function)

        if function is CIRCULAR:
            return CIRCULAR

        value = function.value

        if value is not None:
            return Meaning(self._called(value))

        if isinstance(term.function, Member):
            return Meaning(
                container_method(
                    self.meaning(term.function.owner).value,
                    term.function.name,
                    [self.meaning(item).value for item in term.arguments],
                ),
            )

        if isinstance(term.function, Unbound) and not self.is_starred(
            term.function,
        ):
            return Meaning(self._builtin(term.function.name, term.arguments))

        return UNKNOWN

    def _builtin(
        self,
        name: str,
        arguments: Sequence[Term | None],
    ) -> Value | None:
        if name == "zip":
            return Several(
                Fixed(tuple(self._element(item) for item in arguments)),
            )

        if len(arguments) == 0:
            return None

        if name == "type" and len(arguments) == 1:
            value = self.meaning(arguments[0]).value

            return (
                ClassObject(value.of, exact=False)
                if isinstance(value, Instance)
                else None
            )

        if name in _SAME_ITEMS:
            # More may be put in it later.
            return Several(loosened(self._element(arguments[0])))

        if name == "enumerate":
            return Several(Fixed((None, self._element(arguments[0]))))

        if name in _ONE_ITEM and len(arguments) == 1:
            return self._element(arguments[0])

        return None

    def _part(
        self,
        term: Part,
    ) -> Meaning:
        whole = self.meaning(term.whole)

        if whole is CIRCULAR:
            return CIRCULAR

        value = whole.value

        if term.how == "element":
            return Meaning(self._element(term.whole))

        if term.how == "entered":
            return Meaning(
                value.entered
                if isinstance(value, Context)
                else self._special_method(value, "__enter__", "__aenter__"),
            )

        if term.how == "raised":
            return Meaning(
                Instance(value.of)
                if isinstance(value, ClassObject)
                else None,
            )

        if term.how == "values":
            return Meaning(
                value.item if isinstance(value, Keyed) else None,
            )

        if term.how == "slice":
            return Meaning(value if isinstance(value, Several) else None)

        return Meaning(self._item(value, term.index))

    def _item(
        self,
        value: Value | None,
        index: int | None,
    ) -> Value | None:
        if isinstance(value, (Several, Keyed)):
            return value.item

        if isinstance(value, Fixed):
            if index is None:
                return all_merged(value.items)

            in_range = -len(value.items) <= index < len(value.items)

            return value.items[index] if in_range else None

        return self._special_method(value, "__getitem__")

    def _element(
        self,
        term: Term | None,
    ) -> Value | None:
        """What a loop over this gives each time."""

        value = self.meaning(term).value

        if isinstance(value, Keyed):
            return value.key

        if isinstance(value, Fixed):
            return all_merged(value.items)

        if isinstance(value, Instance):
            value = self._special_method(value, "__iter__", "__aiter__")

        return value.item if isinstance(value, Several) else None

    def _either(
        self,
        term: Either,
    ) -> Meaning:
        meanings = [self.meaning(choice) for choice in term.choices]
        known = [item.value for item in meanings if item is not CIRCULAR]

        return Meaning(all_merged(known)) if known else CIRCULAR

    def _display(
        self,
        term: Display,
    ) -> Meaning:
        values = tuple(self.meaning(item).value for item in term.items)

        if term.kind == "tuple":
            return Meaning(Fixed(values))

        # More may be put in a dict or list later.
        item = loosened(all_merged(values))

        if term.kind == "dict":
            return Meaning(Keyed(None, item))

        return Meaning(Several(item))
