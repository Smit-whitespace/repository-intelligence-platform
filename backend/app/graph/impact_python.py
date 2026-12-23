"""What Python classes and functions are, before and after a change.

For ``impact_calls.py`` and ``impact_removed.py``. A path that is no
Python file, or was not read, gives the careful answer. Standard library
only.
"""

from collections.abc import Mapping

from app.graph.call_change import Parameters
from app.graph.python_classes import is_replaced
from app.graph.python_names import Names
from app.graph.python_terms import ClassFacts, FunctionFacts, PythonFile
from app.graph.resolver import Resolver
from app.graph.snapshot import Readings, Snapshot


class PythonFacts:
    """Questions about the changed files; ``old`` asks about ``head``."""

    def __init__(
        self,
        head: Mapping[str, str],
        index: Mapping[str, str],
        readings: Readings,
        now: Snapshot,
    ) -> None:
        self._head = head
        self._index = index
        self._readings = readings
        self._now = now
        self._names: Names | None = None

    def is_fixture(
        self,
        path: str,
        name: str,
    ) -> bool:
        """Whether pytest calls this function, and gives its arguments."""

        return any(
            facts.fixture_name is not None
            for facts in self._functions(path, name, old=False)
        )

    def is_property(
        self,
        path: str,
        name: str,
        *,
        old: bool = False,
    ) -> bool:
        return any(
            facts.is_property for facts in self._functions(path, name, old=old)
        )

    def constructor(
        self,
        path: str,
        name: str,
        *,
        old: bool = False,
    ) -> list[Parameters]:
        """What calling a class takes, its bases included.

        One for each definition of the ``__init__``; empty if not known.
        """

        file = self._python(path, old=old)
        facts = None if file is None else _class_in(file, name)

        if file is None or facts is None:
            return []

        for item in self._order(facts):
            if (
                item is None
                or item.is_remade
                or item.has_made_init
                or "__new__" in item.members
            ):
                return []

            if "__init__" not in item.members:
                continue

            syntax = (
                file.syntax if item in file.classes else self._now.syntax(item.path)
            )

            if syntax is None or is_replaced(item.members["__init__"]):
                return []

            return [
                found.parameters
                for found in syntax.definitions
                if found.qualified_name == f"{item.qualified_name}.__init__"
                and found.parameters is not None
            ]

        return [()]

    def may_have(
        self,
        path: str,
        name: str,
        member: str,
    ) -> bool:
        """Whether a class has a member, or may have it unseen.

        It can be set in a method, or come from a base.
        """

        file = self._python(path)
        facts = None if file is None else _class_in(file, name)

        return facts is None or any(
            item is None
            or item.is_remade
            or not {member, "__getattr__", "__getattribute__"}.isdisjoint(
                item.members,
            )
            for item in self._order(facts)
        )

    def _order(
        self,
        facts: ClassFacts,
    ) -> list[ClassFacts | None]:
        """A class and its bases; None for one that is not known."""

        if self._names is None:
            files = {
                item: found
                for item in self._index
                if (found := self._python(item)) is not None
            }
            self._names = Names(
                files,
                Resolver(self._now.paths, self._now.syntax),
            )

        try:
            return [
                item if isinstance(item, ClassFacts) else None
                for item in self._names.order(facts)
            ]

        except RecursionError:
            return [facts, None]

    def _functions(
        self,
        path: str,
        name: str,
        *,
        old: bool,
    ) -> list[FunctionFacts]:
        file = self._python(path, old=old)

        if file is None:
            return []

        owner, _, last = name.rpartition(".")
        members = file.names

        if owner:
            facts = _class_in(file, owner)
            members = {} if facts is None else facts.members

        return [
            value
            for value in (members[last].values if last in members else ())
            if isinstance(value, FunctionFacts)
        ]

    def _python(
        self,
        path: str,
        *,
        old: bool = False,
    ) -> PythonFile | None:
        text = (self._head if old else self._index).get(path)
        # Only what is read already: reading costs time.
        found = None if text is None else self._readings.get(path, text)

        return found if isinstance(found, PythonFile) else None


def _class_in(
    file: PythonFile,
    name: str,
) -> ClassFacts | None:
    return next(
        (item for item in file.classes if item.qualified_name == name),
        None,
    )
