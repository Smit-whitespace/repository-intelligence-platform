"""Compare the uses that the graph lists with those another tool finds.

The other tool, the oracle, is mypy for Python and the TypeScript compiler
for TypeScript and JavaScript. A use is a place: a file, a line and the
definition used there. Two uses of one definition on one line are one place.
"""

from collections import Counter
from collections.abc import Callable, Collection, Iterable, Mapping
from dataclasses import dataclass
from typing import Literal

from app.graph.snapshot import Snapshot
from app.graph.uses import DefinitionKey, UseKind, is_test_path

Kind = Literal["class", "function", "method", "value"]
Place = tuple[DefinitionKey, str, int]
"""The definition used, and the file and line it is used in."""

THROUGH = "through a base class or an override"

# The needed numbers, from the plan of Sprint 20.
PRECISION = 0.95
RECALL = 0.95
RECALL_OF_PYTHON_METHODS = 0.90


class ToolMissing(Exception):
    """What is needed to measure a language is not there; says what."""


@dataclass(frozen=True)
class Listed:
    """What the graph lists for one language."""

    definitions: Mapping[DefinitionKey, Kind]
    places: frozenset[Place]
    # Uses the oracle cannot confirm: what they are, and how many.
    unconfirmed: Mapping[str, int]
    files: frozenset[str]


@dataclass(frozen=True)
class Answer:
    """What an oracle finds."""

    places: frozenset[Place]
    interface_methods: frozenset[DefinitionKey]
    files: frozenset[str]
    """The files it read."""

    unknown: frozenset[tuple[str, int]] = frozenset()
    """File and line of members of objects whose type it does not know."""


@dataclass(frozen=True)
class Score:
    listed: int
    expected: int
    both: int

    @property
    def precision(self) -> float | None:
        """How many of the listed uses are real; None if none is listed."""

        return self.both / self.listed if self.listed else None

    @property
    def recall(self) -> float | None:
        """How many of the real uses are listed; None if there are none."""

        return self.both / self.expected if self.expected else None


@dataclass(frozen=True)
class _Facts:
    """What the rows ask about a place."""

    kind: Kind | None  # None if the graph has no such definition
    name: str  # qualified
    in_class: bool
    on_interface: bool
    in_test: bool

    @property
    def is_constructor(self) -> bool:
        return self.in_class and self.name.endswith((".__init__", ".constructor"))

    @property
    def is_method(self) -> bool:
        return self.kind == "method" and self.in_class and not self.is_constructor

    @property
    def is_public(self) -> bool:
        return not self.name.rpartition(".")[2].startswith(("_", "#"))


@dataclass(frozen=True)
class Row:
    name: str
    holds: str
    has: Callable[[_Facts], bool]
    needed_precision: float | None = None
    needed_recall: float | None = None


@dataclass(frozen=True)
class Language:
    name: str
    suffixes: tuple[str, ...]
    unconfirmed: frozenset[UseKind]
    """The kinds of use the oracle says nothing about."""

    rows: tuple[Row, ...]


_ALL = Row(
    "All uses",
    "every use compared, whatever it uses",
    lambda item: item.kind is not None,
    needed_precision=PRECISION,
)
_FUNCTIONS = Row(
    "Functions",
    "functions at the top level of a file",
    lambda item: item.kind == "function",
    needed_recall=RECALL,
)
_CLASSES = Row(
    "Classes",
    "classes, by name or by making an object",
    lambda item: item.kind == "class",
    needed_recall=RECALL,
)

PYTHON = Language(
    name="Python",
    suffixes=(".py",),
    unconfirmed=frozenset({"import", "type", "test"}),
    rows=(
        _ALL,
        _FUNCTIONS,
        _CLASSES,
        Row(
            "Constructors",
            "a written __init__, by making an object or by super()",
            lambda item: item.is_constructor,
            needed_recall=RECALL,
        ),
        Row(
            "Public methods outside tests",
            "used in files that are no tests; without interface methods",
            lambda item: (
                item.is_method and item.is_public and not item.on_interface and not item.in_test
            ),
            needed_recall=RECALL_OF_PYTHON_METHODS,
        ),
        Row(
            "Methods outside tests",
            "the same with private and interface methods",
            lambda item: item.is_method and not item.in_test,
            needed_recall=RECALL_OF_PYTHON_METHODS,
        ),
        Row(
            "Interface methods",
            "methods of a Protocol, where mypy names the Protocol's own",
            lambda item: item.is_method and item.on_interface,
        ),
        Row(
            "All methods",
            "every method but constructors, tests included",
            lambda item: item.is_method,
        ),
        Row(
            "Other top-level names",
            "constants, variables and type aliases of a file",
            lambda item: item.kind == "value",
        ),
    ),
)

TYPESCRIPT = Language(
    name="TypeScript",
    suffixes=(".ts", ".tsx", ".js", ".jsx", ".mts", ".cts", ".mjs", ".cjs"),
    unconfirmed=frozenset(),
    rows=(
        _ALL,
        Row(
            "Top-level names",
            "definitions without a dot in their name, the next two rows included",
            lambda item: item.kind is not None and "." not in item.name,
            needed_recall=RECALL,
        ),
        _FUNCTIONS,
        _CLASSES,
        Row(
            "Constructors",
            "a written constructor, by new or by super()",
            lambda item: item.is_constructor,
        ),
        Row(
            "Methods",
            "methods of classes",
            lambda item: item.is_method and not item.on_interface,
        ),
        Row(
            "Interface methods",
            "calls of a member of an interface or object type, which the graph does not define",
            lambda item: item.on_interface,
        ),
        Row(
            "Fields and members of objects",
            "functions and values in an object at the top level of a file",
            lambda item: item.kind is not None and "." in item.name and not item.in_class,
        ),
    ),
)


@dataclass(frozen=True)
class RowResult:
    row: Row
    score: Score

    @property
    def is_missed(self) -> bool:
        return _is_under(self.score.precision, self.row.needed_precision) or _is_under(
            self.score.recall, self.row.needed_recall
        )


@dataclass(frozen=True)
class Comparison:
    rows: tuple[RowResult, ...]
    wrong: tuple[Place, ...]
    missed: tuple[Place, ...]
    not_defined: int
    """Uses found by the oracle of what the graph has no definition for."""

    not_compared: tuple[str, ...]
    """Files the graph read and the oracle did not."""

    @property
    def is_missed(self) -> bool:
        return any(item.is_missed for item in self.rows)


def _is_under(share: float | None, needed: float | None) -> bool:
    return share is not None and needed is not None and share < needed


def listed_uses(snapshot: Snapshot, language: Language) -> Listed:
    """The uses the graph lists, without those the oracle can't confirm."""

    definitions: dict[DefinitionKey, Kind] = {}
    places: set[Place] = set()
    unconfirmed: Counter[str] = Counter()
    files: set[str] = set()

    for path in sorted(snapshot.paths):
        syntax = snapshot.syntax(path)

        if syntax is None or not path.lower().endswith(language.suffixes):
            continue

        files.add(path)

        for item in syntax.definitions:
            key = (path, item.qualified_name)

            # ``type X`` beside ``class X``: the one that says more counts.
            if definitions.get(key, "value") == "value":
                definitions[key] = item.kind

        for use in snapshot.uses_in(path):
            if use.through is not None:
                unconfirmed[THROUGH] += 1

            elif use.kind in language.unconfirmed:
                unconfirmed[use.kind] += 1

            else:
                places.add((use.target, path, use.line))

    return Listed(definitions, frozenset(places), dict(unconfirmed), frozenset(files))


def compare(language: Language, listed: Listed, answer: Answer) -> Comparison:
    """Match the two sets of uses, in the files that both have read."""

    files = listed.files & answer.files
    mine = {place for place in listed.places if place[1] in files}
    theirs = {
        place
        for place in answer.places
        if place[1] in files
        and (place[0] in listed.definitions or place[0] in answer.interface_methods)
    }
    facts = {
        place: _facts(place, listed.definitions, answer.interface_methods)
        for place in mine | theirs
    }

    return Comparison(
        rows=tuple(RowResult(row, _score(row, facts, mine, theirs)) for row in language.rows),
        wrong=_in_order(mine - theirs),
        missed=_in_order(place for place in theirs - mine if place[0] in listed.definitions),
        not_defined=sum(
            place[1] in files and place[0] not in listed.definitions for place in answer.places
        ),
        not_compared=tuple(sorted(listed.files - files)),
    )


def _score(
    row: Row,
    facts: Mapping[Place, _Facts],
    mine: Collection[Place],
    theirs: Collection[Place],
) -> Score:
    held = [place for place, item in facts.items() if row.has(item)]

    return Score(
        listed=sum(place in mine for place in held),
        expected=sum(place in theirs for place in held),
        both=sum(place in mine and place in theirs for place in held),
    )


def _facts(
    place: Place,
    definitions: Mapping[DefinitionKey, Kind],
    interface_methods: Collection[DefinitionKey],
) -> _Facts:
    target, path, _ = place
    owner = target[1].rpartition(".")[0]

    return _Facts(
        kind=definitions.get(target),
        name=target[1],
        in_class=definitions.get((target[0], owner)) == "class",
        on_interface=target in interface_methods,
        in_test=is_test_path(path),
    )


def _in_order(places: Iterable[Place]) -> tuple[Place, ...]:
    return tuple(sorted(places, key=lambda place: (place[1], place[2], place[0])))
