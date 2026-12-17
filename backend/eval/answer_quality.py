"""Score chat answers against the evaluation questions.

The search questions already say which files, symbols and concepts a
question is about. A good answer cites those files, names those symbols
and explains those concepts, and invents nothing. Scoring is deterministic
so two prompt versions can be compared on the same footing. Keyword
coverage only stands in for "a useful explanation", so read the answers
too: every run can write them to a JSON report.
"""

import os
import re
import statistics
import time
from collections.abc import Iterable
from dataclasses import dataclass
from dataclasses import field
from pathlib import Path

from app.chat.models import ChatRequest
from app.chat.service import ChatService
from app.citations.claims import split_sentences, without_labels
from app.citations.models import (
    AnswerCitations,
    CitationStatus,
    ClaimStatus,
    UnverifiedReason,
)
from eval.models import RetrievalTestCase

# Folders that are never part of the repository's own code or docs.
_SKIPPED_DIRECTORIES = {
    ".git",
    ".rip",
    ".local_openclaw",
    ".mypy_cache",
    ".pytest_cache",
    ".ruff_cache",
    ".venv",
    "__pycache__",
    "dist",
    "node_modules",
}

_TEXT_SUFFIXES = {
    ".css",
    ".html",
    ".js",
    ".json",
    ".md",
    ".py",
    ".toml",
    ".ts",
    ".tsx",
    ".txt",
    ".yaml",
    ".yml",
}

_PATH = re.compile(
    r"[\w./\\-]+\.(?:" + "|".join(s[1:] for s in sorted(_TEXT_SUFFIXES)) + r")\b",
)

_IDENTIFIER = re.compile(r"[A-Za-z_][A-Za-z0-9_]{2,}")

_DEFINITION = re.compile(
    r"^\s*(?:(?:async\s+)?def|class)\s+([A-Za-z_]\w*)|^([A-Za-z_]\w*)\s*[:=]",
    re.MULTILINE,
)

_INLINE_CODE = re.compile(r"`([^`\n]+)`")

_FENCED_CODE = re.compile(r"```[^\n]*\n(.*?)```", re.DOTALL)

_WORD = re.compile(r"[a-z0-9]+")

REFUSAL = "couldn't find enough evidence"

SCORER_FILES = (
    "backend/eval/answer_quality.py",
    "backend/tests/eval/test_answer_quality.py",
)
"""This scorer and its tests, left out when RIP's own repository is scored."""


@dataclass(frozen=True)
class Repository:
    """What exists in the repository, to tell real names from invented ones."""

    files: frozenset[str]
    """Every text file, as a POSIX path relative to the root."""

    identifiers: frozenset[str]
    """Every identifier-like word in those files, also without its edge
    underscores, since answers often drop them (``_private`` as ``private``)."""

    mentioned_paths: frozenset[str] = frozenset()
    """Every file path the text mentions, such as runtime files that exist
    only once the app runs (``.rip/project.json``)."""

    @property
    def basenames(self) -> frozenset[str]:
        return frozenset(path.rsplit("/", 1)[-1] for path in self.files)


def load_repository(
    root: Path,
    ignore: Iterable[str] = (),
) -> Repository:
    """Read the file list and identifiers of a repository on disk.

    ``ignore`` lists files or folders, relative to the root, whose text must
    not make names look real: the scorer's own code and tests spell out
    invented names as examples. An ignored file still exists, with the
    names it defines (``def``, ``class``, top-level assignments); the rest
    of its text is left out. An ignored folder is left out entirely.
    """

    ignored = tuple(item.rstrip("/") for item in ignore)

    files: set[str] = set()
    identifiers: set[str] = set()
    mentioned_paths: set[str] = set()

    for directory, subdirectories, names in os.walk(root):
        subdirectories[:] = [
            name for name in subdirectories if name not in _SKIPPED_DIRECTORIES
        ]

        for name in names:
            path = Path(directory, name)

            if path.suffix not in _TEXT_SUFFIXES:
                continue

            relative = path.relative_to(root).as_posix()

            if any(relative.startswith(item + "/") for item in ignored):
                continue

            files.add(relative)

            try:
                text = path.read_text(encoding="utf-8", errors="ignore")

            except OSError:
                continue

            if relative in ignored:
                for match in _DEFINITION.finditer(text):
                    identifiers.add(match.group(1) or match.group(2))

                continue

            for name in _IDENTIFIER.findall(text):
                identifiers.add(name)
                identifiers.add(name.strip("_"))

            mentioned_paths.update(_normal_path(m) for m in _PATH.findall(text))

    return Repository(
        files=frozenset(files),
        identifiers=frozenset(identifiers),
        mentioned_paths=frozenset(mentioned_paths),
    )


def _normal_path(
    path: str,
) -> str:
    """POSIX separators, without ``./``, ``~/`` or a dot folder's dot.

    ``~/.rip/models.json`` and ``backend/.rip/x.json``
    become ``rip/models.json`` and ``backend/rip/x.json``.
    """

    parts = (part.lstrip("~.") for part in path.replace("\\", "/").split("/"))

    return "/".join(part for part in parts if part)


def _same_file(
    one: str,
    other: str,
) -> bool:
    """Equal, or one is the other with more leading folders."""

    return one == other or one.endswith("/" + other) or other.endswith("/" + one)


def _cited(
    answer: str,
    path: str,
) -> bool:
    """A file counts as cited by its full path or by its file name."""

    return path in answer or path.rsplit("/", 1)[-1] in answer


def _stem(
    word: str,
) -> str:
    # Short enough that "storage" meets "stores" and "streaming" meets
    # "stream", long enough that most unrelated words do not collide.
    return word[: 4 if len(word) <= 7 else 6]


def _explains(
    answer_stems: set[str],
    concept: str,
) -> bool:
    """A concept counts as covered when every word of it appears, loosely."""

    words = [w for w in _WORD.findall(concept.lower()) if len(w) >= 3]

    return bool(words) and all(_stem(w) in answer_stems for w in words)


def _share(
    hits: int,
    total: int,
) -> float | None:
    return hits / total if total else None


def invented_paths(
    answer: str,
    repository: Repository,
) -> list[str]:
    """File paths the answer mentions that are not in the repository."""

    invented: list[str] = []

    for match in _PATH.findall(answer):
        path = _normal_path(match)

        if "/" in path:
            # Folders count: a bare mentioned "project.json" must not vouch
            # for "a_typo/project.json".
            known = any(
                _same_file(path, other)
                for other in repository.files | repository.mentioned_paths
                if "/" in other
            )
        else:
            known = path in repository.basenames or any(
                other.rsplit("/", 1)[-1] == path
                for other in repository.mentioned_paths
            )

        if not known and path not in invented:
            invented.append(path)

    return invented


def invented_identifiers(
    answer: str,
    repository: Repository,
) -> list[str]:
    """Names in the answer's code spans that appear nowhere in the repository."""

    code = _INLINE_CODE.findall(answer) + _FENCED_CODE.findall(answer)

    invented: list[str] = []

    for span in code:
        # Paths are checked by invented_paths; their parts are not names.
        span = _PATH.sub(" ", span)

        for name in _IDENTIFIER.findall(span):
            known = name in repository.identifiers or (
                name.strip("_") in repository.identifiers
            )

            if not known and name not in invented:
                invented.append(name)

    return invented


@dataclass
class AnswerScore:
    """How one answer measures up to its question's expectations."""

    query: str
    answer: str
    seconds: float
    file_coverage: float | None
    symbol_coverage: float | None
    concept_coverage: float | None
    invented_paths: list[str] = field(default_factory=list)
    invented_identifiers: list[str] = field(default_factory=list)
    sentences: int = 0
    """Every sentence of the answer, as ``split_sentences`` finds them."""

    claim_count: int = 0
    """The sentences among them that name code, so a reader can check them."""

    claims: list[dict[str, object]] = field(default_factory=list)
    """The claims with their status, as JSON; empty without citations."""

    excerpts: dict[str, dict[str, object]] = field(default_factory=dict)
    """What each label of the answer points at, as JSON; empty without citations."""

    file_coverage_with_citations: float | None = None
    """Like ``file_coverage``, but a valid excerpt also counts as citing its file."""

    @property
    def refused(self) -> bool:
        return REFUSAL in self.answer.lower().replace("’", "'")

    @property
    def words(self) -> int:
        # Labels are not words the answer says.
        return len(without_labels(self.answer).split())

    @property
    def coverage(self) -> float:
        """The mean of whichever coverages the question defines."""

        parts = [
            part
            for part in (
                self.file_coverage,
                self.symbol_coverage,
                self.concept_coverage,
            )
            if part is not None
        ]

        return sum(parts) / len(parts) if parts else 0.0

    @property
    def coverage_with_citations(self) -> float:
        """``coverage``, with ``file_coverage_with_citations`` in place of file coverage."""

        parts = [
            part
            for part in (
                self.file_coverage_with_citations,
                self.symbol_coverage,
                self.concept_coverage,
            )
            if part is not None
        ]

        return sum(parts) / len(parts) if parts else 0.0

    @property
    def invented(self) -> int:
        return len(self.invented_paths) + len(self.invented_identifiers)


def score_answer(
    case: RetrievalTestCase,
    answer: str,
    repository: Repository,
    seconds: float = 0.0,
    citations: AnswerCitations | None = None,
) -> AnswerScore:
    """Score one answer against its question.

    Citation labels are not part of what the answer says, so every score
    reads the answer without them; ``AnswerScore.answer`` keeps the original.
    ``citations`` says how the answer's claims and labels checked out.
    """

    text = without_labels(answer).replace("\\", "/")

    answer_stems = {_stem(w) for w in _WORD.findall(text.lower())}

    files = case.expected_file_paths
    symbols = case.expected_symbols or []
    concepts = case.expected_concepts or []

    sentences = split_sentences(answer)
    valid_paths = [
        excerpt.path
        for excerpt in (citations.excerpts.values() if citations else ())
        if excerpt.status is CitationStatus.VALID and excerpt.path is not None
    ]

    return AnswerScore(
        query=case.query,
        answer=answer,
        seconds=seconds,
        file_coverage=_share(sum(_cited(text, f) for f in files), len(files)),
        symbol_coverage=_share(sum(s in text for s in symbols), len(symbols)),
        concept_coverage=_share(
            sum(_explains(answer_stems, c) for c in concepts),
            len(concepts),
        ),
        invented_paths=invented_paths(text, repository),
        invented_identifiers=invented_identifiers(text, repository),
        sentences=len(sentences),
        claim_count=sum(sentence.is_claim for sentence in sentences),
        claims=[claim.model_dump(mode="json") for claim in citations.claims]
        if citations
        else [],
        excerpts={
            label: excerpt.model_dump(mode="json")
            for label, excerpt in citations.excerpts.items()
        }
        if citations
        else {},
        file_coverage_with_citations=_share(
            sum(
                _cited(text, f) or any(_same_file(f, path) for path in valid_paths)
                for f in files
            ),
            len(files),
        ),
    )


def _mean(
    values: Iterable[float | None],
) -> float | None:
    present = [v for v in values if v is not None]

    return sum(present) / len(present) if present else None


def summarize_scores(
    scores: list[AnswerScore],
) -> dict[str, float | None]:
    """Averages across a set of answers."""

    total = max(len(scores), 1)

    sentences = sum(s.sentences for s in scores)
    claims = [claim for s in scores for claim in s.claims]

    summary: dict[str, float | None] = {
        "answers": len(scores),
        "coverage": _mean(s.coverage for s in scores),
        "file_coverage": _mean(s.file_coverage for s in scores),
        "symbol_coverage": _mean(s.symbol_coverage for s in scores),
        "concept_coverage": _mean(s.concept_coverage for s in scores),
        "answers_with_invented_names": sum(1 for s in scores if s.invented) / total,
        "invented_names_per_answer": sum(s.invented for s in scores) / total,
        "refusals": sum(1 for s in scores if s.refused) / total,
        "words": _mean(float(s.words) for s in scores),
        "seconds": _mean(s.seconds for s in scores),
        "claims_per_answer": (
            sum(s.claim_count for s in scores) / len(scores) if scores else None
        ),
        # One stuck answer can repeat itself dozens of times and drag the mean.
        "claims_per_answer_median": (
            float(statistics.median(s.claim_count for s in scores)) if scores else None
        ),
        "claim_sentences": _share(sum(s.claim_count for s in scores), sentences),
        "coverage_with_citations": _mean(s.coverage_with_citations for s in scores),
    }

    # Without citations nothing was checked, so there is nothing to report.
    if claims or any(s.excerpts for s in scores):
        summary["cited_claims"] = _share(
            sum(claim["status"] == ClaimStatus.CITED for claim in claims),
            len(claims),
        )

        for reason in UnverifiedReason:
            summary[f"unverified_{reason.value}"] = _share(
                sum(claim["reason"] == reason for claim in claims),
                len(claims),
            )

    return summary


def evaluate_answers(
    chat_service: ChatService,
    cases: list[RetrievalTestCase],
    root: Path,
    repository: Repository | None = None,
) -> list[AnswerScore]:
    """Ask every question through the chat service and score each answer."""

    repository = repository or load_repository(root, ignore=SCORER_FILES)

    scores: list[AnswerScore] = []

    for case in cases:
        started = time.perf_counter()

        response = chat_service.chat(
            ChatRequest(
                query=case.query,
                root_directory=str(root),
            ),
        )

        scores.append(
            score_answer(
                case,
                response.content,
                repository,
                seconds=time.perf_counter() - started,
                citations=response.citations,
            ),
        )

    return scores
