"""Compare the uses that the graph lists with those another tool finds.

The other tool, the oracle, is mypy for Python and the TypeScript compiler
for TypeScript and JavaScript. A use is a place: a file, a line and the
definition used there. Two uses of one definition on one line are one place.
"""

from collections import Counter
from collections.abc import Callable, Collection, Iterable, Mapping
from dataclasses import dataclass, replace
from typing import Literal, TypeGuard, get_args

from app.graph.snapshot import Snapshot
from app.graph.uses import DefinitionKey, UseKind, is_test_path

Kind = Literal["class", "function", "method", "value"]
Place = tuple[DefinitionKey, str, int]
"""The definition used, and the file and line it is used in."""

CALLED = "called interface member"
"""What an oracle says of a call that ends at an interface or object type."""

VARIABLE = "variable"
"""A Python variable of a file. The graph lists those with an assignment."""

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

    places: Mapping[Place, str]
    """What is used at each place. A ``Kind`` is written in the code, and the
    graph should have a definition of it. Anything else says what it is that
    the graph leaves out by design, such as a field."""

    interface_methods: frozenset[DefinitionKey]
    files: frozenset[str]
    """The files it read."""

    unknown: frozenset[tuple[str, int, str]] = frozenset()
    """Members of objects whose type it does not know, or whose class has a
    base it does not know: file, line and name."""

    classes: frozenset[DefinitionKey] = frozenset()
    """Every class written in the files, also one without a use. It tells the
    methods of a class that the graph does not list from other members."""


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

    kind: Kind | None  # None if the graph leaves it out by design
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
_NOT_SEEN = "; missed imports and annotations are not seen, mypy says nothing of them"

PYTHON = Language(
    name="Python",
    suffixes=(".py",),
    unconfirmed=frozenset({"import", "type", "test"}),
    rows=(
        _ALL,
        replace(_FUNCTIONS, holds=_FUNCTIONS.holds + _NOT_SEEN),
        replace(_CLASSES, holds=_CLASSES.holds + _NOT_SEEN),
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
            "calls of a member of an interface or object type, which the graph leaves out",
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
    """Of the missed, those of a definition that the graph does not have."""

    left_out: Mapping[str, int]
    """Uses of what the graph leaves out by design, by what it is."""

    unknown: int
    """Members of objects whose type the oracle does not know, or not
    wholly: these uses are in no number above."""

    unknown_methods: int
    """Of those, the ones with the name of a method the graph defines."""

    not_compared: tuple[str, ...]
    """Files the graph read and the oracle did not."""

    uses_not_compared: int
    """The uses the graph lists in those files."""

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
    kinds: dict[DefinitionKey, Kind] = {
        **dict.fromkeys(answer.classes, "class"),
        **{place[0]: kind for place, kind in answer.places.items() if _is_kind(kind)},
        **listed.definitions,
    }
    theirs: set[Place] = set()
    calls: set[Place] = set()  # of interface members
    left_out: Counter[str] = Counter()

    for place, kind in answer.places.items():
        if place[1] not in files:
            continue

        if _is_kind(kind) or (kind == VARIABLE and place[0] in listed.definitions):
            theirs.add(place)
        else:
            left_out[kind] += 1

            if kind == CALLED:
                calls.add(place)

    facts = {
        place: _facts(place, kinds, on_interface=place[0] in answer.interface_methods)
        for place in mine | theirs
    }
    facts.update({place: _facts(place, {}, on_interface=True) for place in calls})
    methods = {
        name.rpartition(".")[2]
        for (path, name), kind in listed.definitions.items()
        if kind == "method" and kinds.get((path, name.rpartition(".")[0])) == "class"
    }
    unknown = [place for place in answer.unknown if place[0] in files]

    return Comparison(
        rows=tuple(
            RowResult(row, _score(row, facts, mine, theirs | calls)) for row in language.rows
        ),
        wrong=_in_order(mine - theirs),
        missed=_in_order(theirs - mine),
        not_defined=sum(place[0] not in listed.definitions for place in theirs),
        left_out=dict(left_out),
        unknown=len(unknown),
        unknown_methods=sum(name in methods for _, _, name in unknown),
        not_compared=tuple(sorted(listed.files - files)),
        uses_not_compared=len(listed.places) - len(mine),
    )


def _is_kind(kind: str) -> TypeGuard[Kind]:
    return kind in get_args(Kind)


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
    kinds: Mapping[DefinitionKey, Kind],
    *,
    on_interface: bool,
) -> _Facts:
    target, path, _ = place
    owner = target[1].rpartition(".")[0]

    return _Facts(
        kind=kinds.get(target),
        name=target[1],
        in_class=kinds.get((target[0], owner)) == "class",
        on_interface=on_interface,
        in_test=is_test_path(path),
    )


def _in_order(places: Iterable[Place]) -> tuple[Place, ...]:
    return tuple(sorted(places, key=lambda place: (place[1], place[2], place[0])))
