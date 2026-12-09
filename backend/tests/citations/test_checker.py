"""Tests for checking an answer's citations against the files as they are now."""

import time
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from app.citations.checker import MAX_LABELS_PER_CLAIM, CitationChecker, with_paths
from app.citations.models import (
    AnswerCitations,
    CitationStatus,
    ClaimStatus,
    CitedExcerpt,
    Excerpt,
    ShownRange,
    UnverifiedReason,
)
from app.citations.excerpts import split_excerpts
from app.core.storage.locations import project_metadata_path
from app.repository.chunking import RepositoryChunker
from app.repository.documents import RepositoryDocumentLoader
from app.repository.metadata import RepositoryMetadataExtractor
from app.repository.models import RepositoryEntry
from app.workspace.exceptions import WorkspaceError
from app.workspace.service import RepositoryWorkspace
from app.workspace.symbols import PythonSymbolExtractor

SOURCE = "import os\n\n\ndef run():\n    return 1\n\n\ndef stop():\n    return 2\n"


def _register(root: Path) -> Path:
    metadata_path = project_metadata_path(root)
    metadata_path.parent.mkdir(parents=True, exist_ok=True)
    metadata_path.write_bytes(b"{}")
    return root


def _open(root: str | Path) -> RepositoryWorkspace:
    return RepositoryWorkspace.open(
        root_directory=root,
        retrieval_service=MagicMock(),
        symbol_extractor=PythonSymbolExtractor(),
    )


def _excerpt(label: str, start: int, end: int, text: str, path: str = "a.py") -> Excerpt:
    return Excerpt(label=label, path=path, start_line=start, end_line=end, text=text)


RUN = _excerpt("E1", 4, 5, "def run():\n    return 1")


@pytest.fixture
def project(tmp_path: Path) -> Path:
    root = _register(tmp_path / "repo")
    (root / "a.py").write_bytes(SOURCE.encode())
    return root


@pytest.fixture
def checker() -> CitationChecker:
    return CitationChecker(_open)


def _status(result: AnswerCitations, label: str = "E1") -> CitationStatus:
    return result.excerpts[label].status


def test_valid_when_the_lines_are_unchanged(checker: CitationChecker, project: Path) -> None:
    result = checker.check("`run` returns one [E1].", [RUN], str(project))

    assert _status(result) == CitationStatus.VALID
    assert result.excerpts["E1"] == CitedExcerpt(
        path="a.py", start_line=4, end_line=5, status=CitationStatus.VALID
    )
    assert result.claims[0].status == ClaimStatus.CITED
    assert result.claims[0].reason is None
    assert result.claims[0].labels == ["E1"]


def test_still_valid_after_an_edit_elsewhere_that_moves_no_lines(
    checker: CitationChecker, project: Path
) -> None:
    (project / "a.py").write_bytes(SOURCE.replace("import os", "import re").encode())

    assert _status(checker.check("`run` is here [E1].", [RUN], str(project))) == CitationStatus.VALID


def test_stale_after_a_line_is_added_above(checker: CitationChecker, project: Path) -> None:
    (project / "a.py").write_bytes(b"import sys\n" + SOURCE.encode())

    result = checker.check("`run` is here [E1].", [RUN], str(project))

    assert _status(result) == CitationStatus.STALE
    assert result.claims[0].status == ClaimStatus.UNVERIFIED
    assert result.claims[0].reason == UnverifiedReason.STALE


def test_stale_when_the_file_is_deleted(checker: CitationChecker, project: Path) -> None:
    (project / "a.py").unlink()

    assert _status(checker.check("`run` is here [E1].", [RUN], str(project))) == CitationStatus.STALE


def test_stale_when_the_file_got_shorter(checker: CitationChecker, project: Path) -> None:
    (project / "a.py").write_bytes(b"def run():\n")

    assert _status(checker.check("`run` is here [E1].", [RUN], str(project))) == CitationStatus.STALE


def test_stale_when_the_range_is_cut_to_the_end_of_the_file(
    checker: CitationChecker, project: Path
) -> None:
    # The file ends inside the cited range: the lines that are left are a prefix, not a match.
    (project / "a.py").write_bytes(b"\n\n\ndef run():\n")

    assert _status(checker.check("`run` is here [E1].", [RUN], str(project))) == CitationStatus.STALE


def test_stale_when_the_workspace_cannot_be_opened(project: Path) -> None:
    def refuse(root: str | Path) -> RepositoryWorkspace:
        raise WorkspaceError("not registered")

    result = CitationChecker(refuse).check("`run` is here [E1].", [RUN], str(project))

    assert _status(result) == CitationStatus.STALE


def test_stale_when_the_opener_hits_the_disk_error(project: Path) -> None:
    def refuse(root: str | Path) -> RepositoryWorkspace:
        raise OSError("gone")

    assert _status(CitationChecker(refuse).check("`run` [E1].", [RUN], str(project))) == (
        CitationStatus.STALE
    )


def test_stale_when_reading_raises(project: Path) -> None:
    workspace = MagicMock()
    workspace.read_file.side_effect = PermissionError("locked")

    result = CitationChecker(lambda root: workspace).check("`run` [E1].", [RUN], str(project))

    assert _status(result) == CitationStatus.STALE


def test_stale_when_the_read_was_cut_short(project: Path) -> None:
    # A capped read can look like the excerpt's first lines; it must never count as a match.
    workspace = MagicMock()
    workspace.read_file.return_value = MagicMock(
        content=RUN.text + "\n", start_line=4, end_line=5, truncated=True
    )

    result = CitationChecker(lambda root: workspace).check("`run` [E1].", [RUN], str(project))

    assert _status(result) == CitationStatus.STALE


def test_stale_when_the_read_returns_other_lines_than_asked(project: Path) -> None:
    workspace = MagicMock()
    workspace.read_file.return_value = MagicMock(
        content=RUN.text + "\n", start_line=4, end_line=4, truncated=False
    )

    result = CitationChecker(lambda root: workspace).check("`run` [E1].", [RUN], str(project))

    assert _status(result) == CitationStatus.STALE


def test_valid_for_a_crlf_file(checker: CitationChecker, project: Path) -> None:
    (project / "a.py").write_bytes(SOURCE.replace("\n", "\r\n").encode())

    assert _status(checker.check("`run` is here [E1].", [RUN], str(project))) == CitationStatus.VALID


def test_valid_for_the_last_line_without_a_final_newline(
    checker: CitationChecker, project: Path
) -> None:
    (project / "a.py").write_bytes(b"\n\n\ndef run():\n    return 1")

    assert _status(checker.check("`run` is here [E1].", [RUN], str(project))) == CitationStatus.VALID


def test_no_project_root_makes_a_cited_label_stale(checker: CitationChecker) -> None:
    result = checker.check("`run` is here [E1].", [RUN], None)

    assert _status(result) == CitationStatus.STALE
    assert result.claims[0].reason == UnverifiedReason.STALE


def test_no_root_and_no_label_is_missing(checker: CitationChecker) -> None:
    result = checker.check("`run` does a thing.", [], None)

    assert result.claims[0].status == ClaimStatus.UNVERIFIED
    assert result.claims[0].reason == UnverifiedReason.MISSING


def test_each_excerpt_is_read_once_and_only_if_cited(project: Path) -> None:
    workspace = _open(project)
    workspace.read_file = MagicMock(wraps=workspace.read_file)  # type: ignore[method-assign]
    other = _excerpt("E2", 1, 1, "import os")
    checker = CitationChecker(lambda root: workspace)

    checker.check("`run` is here [E1]. `run` again [E1]. `run` once more [E1].", [RUN, other], str(project))

    assert workspace.read_file.call_count == 1  # type: ignore[attr-defined]


def test_nothing_is_opened_when_no_known_label_is_cited(project: Path) -> None:
    opener = MagicMock()

    result = CitationChecker(opener).check("`run` is here [E9].", [RUN], str(project))

    opener.assert_not_called()
    assert _status(result, "E9") == CitationStatus.UNKNOWN


def test_reasons_missing_unknown_stale(checker: CitationChecker, project: Path) -> None:
    (project / "a.py").write_bytes(b"x\n")
    answer = "`run` has none. `run` has a ghost [E9]. `run` is old [E1]."

    claims = checker.check(answer, [RUN], str(project)).claims

    assert [c.reason for c in claims] == [
        UnverifiedReason.MISSING,
        UnverifiedReason.UNKNOWN,
        UnverifiedReason.STALE,
    ]
    assert all(c.status == ClaimStatus.UNVERIFIED for c in claims)
    assert claims[0].labels == []


def test_stale_wins_over_unknown(checker: CitationChecker, project: Path) -> None:
    (project / "a.py").write_bytes(b"x\n")

    claim = checker.check("`run` is old [E1, E9].", [RUN], str(project)).claims[0]

    assert claim.reason == UnverifiedReason.STALE


def test_one_valid_and_one_unknown_label_is_cited(checker: CitationChecker, project: Path) -> None:
    claim = checker.check("`run` is here [E1, E9].", [RUN], str(project)).claims[0]

    assert claim.status == ClaimStatus.CITED
    assert claim.reason is None
    assert claim.labels == ["E1", "E9"]


def test_one_valid_and_one_stale_label_is_cited(checker: CitationChecker, project: Path) -> None:
    moved = _excerpt("E2", 1, 2, "import sys\nimport os")

    claim = checker.check("`run` is here [E1, E2].", [RUN, moved], str(project)).claims[0]

    assert claim.status == ClaimStatus.CITED


def test_too_broad_even_when_all_labels_are_valid(checker: CitationChecker, project: Path) -> None:
    excerpts = [_excerpt(f"E{n}", 4, 5, RUN.text) for n in range(1, 5)]

    result = checker.check("`run` is everywhere [E1-E4].", excerpts, str(project))

    assert MAX_LABELS_PER_CLAIM == 3
    assert result.claims[0].status == ClaimStatus.UNVERIFIED
    assert result.claims[0].reason == UnverifiedReason.TOO_BROAD
    assert result.claims[0].labels == ["E1", "E2", "E3", "E4"]
    assert all(_status(result, f"E{n}") == CitationStatus.VALID for n in range(1, 5))


def test_three_labels_are_not_too_broad(checker: CitationChecker, project: Path) -> None:
    excerpts = [_excerpt(f"E{n}", 4, 5, RUN.text) for n in range(1, 4)]

    claim = checker.check("`run` is here [E1-E3].", excerpts, str(project)).claims[0]

    assert claim.status == ClaimStatus.CITED


def test_a_label_on_a_sentence_without_code_is_listed_but_not_a_claim(
    checker: CitationChecker, project: Path
) -> None:
    result = checker.check("This is the entry point [E1].", [RUN], str(project))

    assert result.claims == []
    assert _status(result) == CitationStatus.VALID


def test_labels_inside_fenced_code_are_not_used(checker: CitationChecker, project: Path) -> None:
    answer = "`run` is here [E1].\n\n```text\nsee [E2]\n```\n"

    result = checker.check(answer, [RUN, _excerpt("E2", 1, 1, "import os")], str(project))

    assert list(result.excerpts) == ["E1"]


def test_an_unclosed_fence_is_not_fenced_code(checker: CitationChecker, project: Path) -> None:
    result = checker.check("```\n`run` is here [E1].", [RUN], str(project))

    assert "E1" in result.excerpts


def test_claims_keep_the_text_of_the_sentence(checker: CitationChecker, project: Path) -> None:
    result = checker.check("`run` returns one [E1]. Nothing else.", [RUN], str(project))

    assert [c.text for c in result.claims] == ["`run` returns one [E1]."]


def test_an_empty_answer_has_no_claims(checker: CitationChecker, project: Path) -> None:
    result = checker.check("", [RUN], str(project))

    assert result.claims == []
    assert result.excerpts == {}


def test_shown_lists_everything_the_model_saw(checker: CitationChecker, project: Path) -> None:
    result = checker.check("No code here.", [RUN, _excerpt("E2", 8, 9, "x", path="b.py")], str(project))

    assert result.shown == [
        ShownRange(path="a.py", start_line=4, end_line=5),
        ShownRange(path="b.py", start_line=8, end_line=9),
    ]


def _shown(*spans: tuple[str, int, int]) -> list[tuple[str, int, int]]:
    excerpts = [_excerpt(f"E{i}", s, e, "x", path=p) for i, (p, s, e) in enumerate(spans, 1)]
    result = CitationChecker(_open).check("", excerpts, None)
    return [(r.path, r.start_line, r.end_line) for r in result.shown]


def test_shown_merges_overlapping_ranges() -> None:
    assert _shown(("a.py", 1, 10), ("a.py", 5, 14)) == [("a.py", 1, 14)]


def test_shown_merges_ranges_with_a_two_line_gap() -> None:
    # Lines 11 and 12 lie between: the blank lines between two functions.
    assert _shown(("a.py", 1, 10), ("a.py", 13, 20)) == [("a.py", 1, 20)]


def test_shown_keeps_ranges_with_a_three_line_gap_apart() -> None:
    assert _shown(("a.py", 1, 10), ("a.py", 14, 20)) == [("a.py", 1, 10), ("a.py", 14, 20)]


def test_shown_merges_ranges_that_touch_and_sorts_them() -> None:
    assert _shown(("a.py", 20, 25), ("a.py", 11, 19), ("a.py", 1, 3)) == [
        ("a.py", 1, 3),
        ("a.py", 11, 25),
    ]


def test_shown_keeps_a_range_inside_another() -> None:
    assert _shown(("a.py", 1, 30), ("a.py", 5, 6)) == [("a.py", 1, 30)]


def test_shown_keeps_files_apart_in_prompt_order() -> None:
    assert _shown(("b.py", 1, 5), ("a.py", 1, 5), ("b.py", 6, 9)) == [
        ("b.py", 1, 9),
        ("a.py", 1, 5),
    ]


def test_shown_is_empty_without_excerpts(checker: CitationChecker) -> None:
    assert checker.check("`run` is here.", [], None).shown == []


def _chunk_and_cite(root: Path, name: str, data: bytes) -> tuple[list[Excerpt], Path]:
    path = root / name
    path.write_bytes(data)
    entry = RepositoryEntry(
        name=name, absolute_path=path, relative_path=Path(name), is_directory=False
    )
    RepositoryMetadataExtractor().enrich(entry)
    document = RepositoryDocumentLoader().load(entry)
    excerpts: list[Excerpt] = []
    for chunk in RepositoryChunker().chunk(document):
        for piece in split_excerpts(chunk.content, chunk.boundary.start_line):
            excerpts.append(
                Excerpt(
                    label=f"E{len(excerpts) + 1}",
                    path=name,
                    start_line=piece.start_line,
                    end_line=piece.end_line,
                    text=piece.text,
                )
            )
    return excerpts, path


@pytest.mark.parametrize("separator", ["\f", "\u2028", "\x1c", "\x85", "\u2029", "\v"])
def test_a_valid_citation_always_matches_the_file_even_with_odd_line_breaks(
    project: Path, separator: str
) -> None:
    # Chunks count lines with splitlines(), the workspace the way editors do: the
    # numbers can differ. A citation may then come out stale, but never wrongly valid.
    body = f"import os\n{separator}\ndef run():\n    return 1\n\n\ndef stop():\n    return 2\n"
    excerpts, _ = _chunk_and_cite(project, "odd.py", body.encode())
    assert excerpts
    answer = " ".join(f"`run` is here [{e.label}]." for e in excerpts)

    result = CitationChecker(_open).check(answer, excerpts, str(project))

    workspace = _open(project)
    for excerpt in excerpts:
        if result.excerpts[excerpt.label].status != CitationStatus.VALID:
            continue
        read = workspace.read_file("odd.py", excerpt.start_line, excerpt.end_line)
        lines = read.content.replace("\r\n", "\n").replace("\r", "\n").removesuffix("\n")
        assert lines == excerpt.text


def test_a_form_feed_shifts_the_chunk_numbers_and_the_citation_is_stale(project: Path) -> None:
    # Pins the disagreement itself: splitlines() counts the form feed as a line break, so
    # the chunk puts "def run" one line later than an editor does. Reading the cited
    # range finds other text, and the citation must not be called valid.
    body = "import os\n\f\ndef run():\n    return 1\n\n\ndef stop():\n    return 2\n"
    excerpts, _ = _chunk_and_cite(project, "ff.py", body.encode())
    run = next(e for e in excerpts if e.text == "def run():")
    assert run.start_line == 4

    result = CitationChecker(_open).check("`run` is here [%s]." % run.label, excerpts, str(project))

    assert result.excerpts[run.label].status == CitationStatus.STALE


def test_with_paths_swaps_each_known_label() -> None:
    citations = AnswerCitations(
        claims=[],
        excerpts={
            "E1": CitedExcerpt(path="a.py", start_line=1, end_line=3, status=CitationStatus.VALID),
            "E9": CitedExcerpt(status=CitationStatus.UNKNOWN),
        },
    )

    assert with_paths("`A` runs [E1, E9].", citations) == "`A` runs [a.py:1-3][E9]."


def _cited(**ranges: tuple[str, int, int]) -> AnswerCitations:
    return AnswerCitations(
        claims=[],
        excerpts={
            label: CitedExcerpt(
                path=path, start_line=start, end_line=end, status=CitationStatus.STALE
            )
            for label, (path, start, end) in ranges.items()
        },
    )


def test_with_paths_writes_one_line_as_a_single_number() -> None:
    assert with_paths("It is [E1].", _cited(E1=("a.py", 12, 12))) == "It is [a.py:12]."


def test_with_paths_expands_ranges_and_shows_stale_labels_too() -> None:
    result = with_paths("Both [E1-E2].", _cited(E1=("a.py", 1, 3), E2=("b.py", 5, 9)))

    assert result == "Both [a.py:1-3][b.py:5-9]."


def test_with_paths_removes_the_backticks_around_a_label() -> None:
    # A backticked label would otherwise turn the new text into a code span.
    result = with_paths("It is `[E1]` and `[E1, E9]`.", _cited(E1=("a.py", 1, 3)))

    assert result == "It is [a.py:1-3] and [a.py:1-3][E9]."


def test_with_paths_leaves_a_label_inside_longer_code_alone() -> None:
    answer = "Use `rows[E1]` and `service.py [E1]` here."

    assert with_paths(answer, _cited(E1=("a.py", 1, 3))) == answer


def test_with_paths_swaps_a_span_of_several_labels() -> None:
    citations = _cited(E1=("a.py", 1, 3), E2=("b.py", 5, 9))

    assert with_paths("See `[E1][E2]` and `[E1], [E2]`.", citations) == (
        "See [a.py:1-3][b.py:5-9] and [a.py:1-3], [b.py:5-9]."
    )


def test_a_label_inside_longer_code_is_not_a_citation(
    checker: CitationChecker, project: Path
) -> None:
    result = checker.check("`service.py [E1]` runs the search.", [RUN], str(project))

    assert result.claims[0].status == ClaimStatus.UNVERIFIED
    assert result.claims[0].reason == UnverifiedReason.MISSING
    assert result.excerpts == {}


def test_with_paths_leaves_a_group_of_more_than_three_labels_as_written() -> None:
    # The checker calls such a claim too broad; expanding [E1-E999] would also
    # make the result a thousand times longer than the answer.
    citations = _cited(E1=("a.py", 1, 3), E2=("a.py", 4, 5), E3=("a.py", 6, 7), E4=("a.py", 8, 9))

    assert with_paths("All [E1-E4], some [E1-E3].", citations) == (
        "All [E1-E4], some [a.py:1-3][a.py:4-5][a.py:6-7]."
    )


def test_with_paths_leaves_fenced_code_alone() -> None:
    answer = "See [E1].\n\n```text\nliteral [E1]\n```\n\nAnd [E1]."

    result = with_paths(answer, _cited(E1=("a.py", 1, 3)))

    assert result == "See [a.py:1-3].\n\n```text\nliteral [E1]\n```\n\nAnd [a.py:1-3]."


def test_with_paths_treats_an_unclosed_fence_as_text() -> None:
    assert with_paths("```\n[E1]", _cited(E1=("a.py", 1, 3))) == "```\n[a.py:1-3]"


def test_with_paths_leaves_unknown_labels_and_plain_text_alone() -> None:
    answer = "No labels, and [E7] is unknown. Also [E] and [x]."

    assert with_paths(answer, _cited(E1=("a.py", 1, 3))) == answer


def test_with_paths_keeps_a_label_without_a_path_as_written() -> None:
    citations = AnswerCitations(
        claims=[], excerpts={"E1": CitedExcerpt(status=CitationStatus.UNKNOWN)}
    )

    assert with_paths("It is [E1].", citations) == "It is [E1]."


def test_with_paths_leaves_the_text_around_a_label_untouched() -> None:
    result = with_paths("a  \t [E1]\n\nb", _cited(E1=("a.py", 1, 3)))

    assert result == "a  \t [a.py:1-3]\n\nb"


@pytest.mark.parametrize(
    "answer",
    [
        "`x` " + "[E1] " * 20000,
        "`x`" + " " * 200000 + "[E1]",
        "`a.b`." * 30000 + " [E1]",
        "```\n" * 30000,
        "`[E1]`" * 30000,
        "[E1-E999]" * 3000,
        "[E1" + ", E1" * 30000 + "]",
        "\r\n" * 100000,
    ],
    ids=range(8),
)
def test_odd_answers_stay_fast_and_never_raise(answer: str, project: Path) -> None:
    started = time.perf_counter()

    result = CitationChecker(_open).check(answer, [RUN], str(project))
    with_paths(answer, result)

    assert time.perf_counter() - started < 5
