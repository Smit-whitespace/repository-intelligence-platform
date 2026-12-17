"""Tests for DefaultContextAssembly."""

from pathlib import Path

from app.citations.claims import without_labels
from app.chat.models import (
    ChatRole,
)
from app.context_assembly.models import (
    ContextAssemblyRequest,
)
from app.context_assembly.service import (
    DefaultContextAssembly,
)
from app.indexing.retrieval_models import (
    SearchResult,
)
from app.repository.models import (
    ChunkBoundary,
    ChunkType,
    RepositoryChunkMetadata,
)


def create_result(
    chunk_id: str = "chunk-1",
    content: str = "def foo():\n    pass",
    relative_path: str = "main.py",
    start_line: int = 1,
    end_line: int = 2,
    similarity: float = 0.8,
) -> SearchResult:
    """Create a sample search result."""

    return SearchResult(
        chunk_id=chunk_id,
        content=content,
        metadata=RepositoryChunkMetadata(
            relative_path=Path(relative_path),
            language="python",
            mime_type="text/x-python",
            sha256="abc123",
        ),
        boundary=ChunkBoundary(
            start_line=start_line,
            end_line=end_line,
            chunk_type=ChunkType.FUNCTION,
        ),
        similarity_score=similarity,
    )


_CONTEXT_MSG_INDEX = 2
_USER_MSG_INDEX = 3


def code_only(context: str) -> str:
    """The context as the code budget counts it: no labels, no closing reminder."""

    return without_labels(context.partition("\n\nRemember:")[0])


class TestDefaultContextAssembly:
    """Tests for DefaultContextAssembly."""

    def test_empty_results_uses_no_context_instruction(
        self,
    ) -> None:
        """No results should use the no-context instruction and skip context."""

        assembly = DefaultContextAssembly()

        response = assembly.assemble(
            ContextAssemblyRequest(
                query="test",
                results=[],
            ),
        )

        assert len(response.prompt.messages) == 2

        system_msg = response.prompt.messages[0]

        assert system_msg.role == ChatRole.SYSTEM

        assert "No repository context is available" in system_msg.content

        assert response.prompt.messages[1].role == ChatRole.USER

    def test_single_result_included(
        self,
    ) -> None:
        """Single result should be in the context block."""

        assembly = DefaultContextAssembly()

        response = assembly.assemble(
            ContextAssemblyRequest(
                query="test",
                results=[
                    create_result(
                        content="def foo(): pass",
                    ),
                ],
            ),
        )

        context = response.prompt.messages[_CONTEXT_MSG_INDEX].content

        assert "File: main.py" in context

        assert "def foo(): pass" in context

    def test_multiple_files_grouped(
        self,
    ) -> None:
        """Results from the same file should be grouped under one header."""

        assembly = DefaultContextAssembly()

        response = assembly.assemble(
            ContextAssemblyRequest(
                query="test",
                results=[
                    create_result(
                        chunk_id="chunk-1",
                        content="def foo(): pass",
                        start_line=1,
                    ),
                    create_result(
                        chunk_id="chunk-2",
                        content="def bar(): pass",
                        start_line=10,
                    ),
                ],
            ),
        )

        context = response.prompt.messages[_CONTEXT_MSG_INDEX].content

        assert context.count("File: main.py") == 1

        assert "def foo(): pass" in context

        assert "def bar(): pass" in context

        foo_pos = context.index("def foo(): pass")

        bar_pos = context.index("def bar(): pass")

        assert foo_pos < bar_pos

    def test_filters_low_similarity_results(
        self,
    ) -> None:
        """Results below min similarity should be excluded."""

        assembly = DefaultContextAssembly(
            min_similarity=0.5,
        )

        response = assembly.assemble(
            ContextAssemblyRequest(
                query="test",
                results=[
                    create_result(
                        chunk_id="good",
                        content="relevant content",
                        similarity=0.9,
                    ),
                    create_result(
                        chunk_id="noise",
                        content="irrelevant noise",
                        similarity=0.1,
                    ),
                ],
            ),
        )

        context = response.prompt.messages[_CONTEXT_MSG_INDEX].content

        assert "relevant content" in context

        assert "irrelevant noise" not in context

    def test_deduplicates_by_content(
        self,
    ) -> None:
        """Duplicate content should be removed, keeping first occurrence."""

        assembly = DefaultContextAssembly()

        response = assembly.assemble(
            ContextAssemblyRequest(
                query="test",
                results=[
                    create_result(
                        chunk_id="first",
                        content="same content",
                        start_line=1,
                    ),
                    create_result(
                        chunk_id="second",
                        content="same content",
                        start_line=5,
                    ),
                ],
            ),
        )

        context = response.prompt.messages[_CONTEXT_MSG_INDEX].content

        assert context.count("same content") == 1

    def test_respects_token_budget(
        self,
    ) -> None:
        """Results exceeding the token budget should be dropped."""

        assembly = DefaultContextAssembly(
            max_context_tokens=7,
        )

        response = assembly.assemble(
            ContextAssemblyRequest(
                query="test",
                results=[
                    create_result(
                        chunk_id="small",
                        content="short",
                        relative_path="small.py",
                        similarity=0.9,
                    ),
                    create_result(
                        chunk_id="large",
                        content="this content is way too long and will exceed the tiny budget that was set for this test",
                        relative_path="large.py",
                        similarity=0.5,
                    ),
                ],
            ),
        )

        context = response.prompt.messages[_CONTEXT_MSG_INDEX].content

        assert "short" in context

        assert "too long" not in context

    def test_most_relevant_file_first(
        self,
    ) -> None:
        """Files should be ordered by best relevance score."""

        assembly = DefaultContextAssembly()

        response = assembly.assemble(
            ContextAssemblyRequest(
                query="test",
                results=[
                    create_result(
                        chunk_id="alpha-chunk",
                        content="alpha content",
                        relative_path="alpha.py",
                        similarity=0.6,
                    ),
                    create_result(
                        chunk_id="beta-chunk",
                        content="beta content",
                        relative_path="beta.py",
                        similarity=0.9,
                    ),
                ],
            ),
        )

        context = response.prompt.messages[_CONTEXT_MSG_INDEX].content

        beta_pos = context.index("beta.py")

        alpha_pos = context.index("alpha.py")

        assert beta_pos < alpha_pos

    def test_chunks_ordered_by_start_line(
        self,
    ) -> None:
        """Chunks within a file should be ordered by start_line."""

        assembly = DefaultContextAssembly()

        response = assembly.assemble(
            ContextAssemblyRequest(
                query="test",
                results=[
                    create_result(
                        chunk_id="chunk-1",
                        content="second chunk",
                        start_line=20,
                    ),
                    create_result(
                        chunk_id="chunk-2",
                        content="first chunk",
                        start_line=1,
                    ),
                ],
            ),
        )

        context = response.prompt.messages[_CONTEXT_MSG_INDEX].content

        first_pos = context.index("first chunk")

        second_pos = context.index("second chunk")

        assert first_pos < second_pos

    def test_user_query_preserved(
        self,
    ) -> None:
        """User query should be the last message."""

        assembly = DefaultContextAssembly()

        response = assembly.assemble(
            ContextAssemblyRequest(
                query="what does foo do?",
                results=[
                    create_result(),
                ],
            ),
        )

        user_message = response.prompt.messages[_USER_MSG_INDEX]

        assert user_message.role == ChatRole.USER

        assert user_message.content == "what does foo do?"

    def test_all_results_within_budget(
        self,
    ) -> None:
        """All results should be included when budget is sufficient."""

        assembly = DefaultContextAssembly(
            max_context_tokens=10000,
        )

        results = [
            create_result(
                chunk_id=f"chunk-{i}",
                content=f"content {i}",
                similarity=0.9 - i * 0.1,
            )
            for i in range(5)
        ]

        response = assembly.assemble(
            ContextAssemblyRequest(
                query="test",
                results=results,
            ),
        )

        context = response.prompt.messages[_CONTEXT_MSG_INDEX].content

        for i in range(5):
            assert f"content {i}" in context

    def test_grounding_instruction_includes_citation_rule(
        self,
    ) -> None:
        """System instruction should tell the model to cite sources."""

        assembly = DefaultContextAssembly()

        response = assembly.assemble(
            ContextAssemblyRequest(
                query="test",
                results=[create_result()],
            ),
        )

        instruction = response.prompt.messages[0].content

        assert "naming the files (by path)" in instruction

        assert "Wrap file paths and code names in backticks" in instruction

        assert "ONLY the repository context" in instruction

        assert "couldn't find enough evidence in the indexed repository" in instruction

    def test_grounding_instruction_forbids_fabrication(
        self,
    ) -> None:
        """System instruction should forbid fabricating code."""

        assembly = DefaultContextAssembly()

        response = assembly.assemble(
            ContextAssemblyRequest(
                query="test",
                results=[create_result()],
            ),
        )

        instruction = response.prompt.messages[0].content

        assert "Never fabricate files, functions, classes, or APIs" in instruction

    def test_instruction_asks_for_an_explanation_not_just_a_pointer(
        self,
    ) -> None:
        """Sprint 14: measured answers improved when asked to explain the flow."""

        assembly = DefaultContextAssembly()

        response = assembly.assemble(
            ContextAssemblyRequest(
                query="test",
                results=[create_result()],
            ),
        )

        instruction = response.prompt.messages[0].content

        assert "Start with a direct answer" in instruction

        assert "how they call or depend on each other" in instruction

    def test_default_context_budget_is_4000_tokens(
        self,
    ) -> None:
        """Sprint 14: 2,000 tokens dropped retrieved code on 6 of 34 questions."""

        assert DefaultContextAssembly()._max_context_tokens == 4000  # noqa: SLF001

    def test_context_overview_included(
        self,
    ) -> None:
        """Context overview should list files and their relevance."""

        assembly = DefaultContextAssembly()

        response = assembly.assemble(
            ContextAssemblyRequest(
                query="test",
                results=[
                    create_result(
                        relative_path="src/main.py",
                        similarity=0.85,
                    ),
                ],
            ),
        )

        overview = response.prompt.messages[1].content

        assert "Context overview:" in overview

        assert str(Path("src/main.py")) in overview

        assert "0.85" in overview

    def test_no_context_all_results_filtered(
        self,
    ) -> None:
        """When all results are filtered out, use no-context path."""

        assembly = DefaultContextAssembly(
            min_similarity=0.9,
        )

        response = assembly.assemble(
            ContextAssemblyRequest(
                query="test",
                results=[
                    create_result(
                        similarity=0.5,
                    ),
                ],
            ),
        )

        assert len(response.prompt.messages) == 2

        system_msg = response.prompt.messages[0]

        assert "No repository context is available" in system_msg.content

    def test_uses_token_counting_not_char_counting(
        self,
    ) -> None:
        """Budget should be enforced by token count, not char length."""

        assembly = DefaultContextAssembly(
            max_context_tokens=7,
        )

        response = assembly.assemble(
            ContextAssemblyRequest(
                query="test",
                results=[
                    create_result(
                        chunk_id="relevant",
                        content="a",
                        relative_path="small.py",
                        similarity=0.9,
                    ),
                    create_result(
                        chunk_id="irrelevant",
                        content="hello world foo bar baz",
                        relative_path="large.py",
                        similarity=0.5,
                    ),
                ],
            ),
        )

        context = response.prompt.messages[_CONTEXT_MSG_INDEX].content

        assert "a" in context

        assert "hello world foo bar baz" not in context

    def test_oversized_file_does_not_block_later_smaller_file(
        self,
    ) -> None:
        """A file that exceeds the budget should not block later files."""

        assembly = DefaultContextAssembly(
            max_context_tokens=20,
        )

        response = assembly.assemble(
            ContextAssemblyRequest(
                query="test",
                results=[
                    create_result(
                        chunk_id="large",
                        content=" ".join(["oversized"] * 100),
                        relative_path="large.py",
                        similarity=0.9,
                    ),
                    create_result(
                        chunk_id="small",
                        content="small relevant snippet",
                        relative_path="small.py",
                        similarity=0.8,
                    ),
                ],
            ),
        )

        context = response.prompt.messages[_CONTEXT_MSG_INDEX].content

        assert "oversized" not in context
        assert "small relevant snippet" in context

    def test_overview_leaves_out_files_the_budget_cut(
        self,
    ) -> None:
        """The overview should name only files whose code is in the context."""

        assembly = DefaultContextAssembly(
            max_context_tokens=20,
        )

        response = assembly.assemble(
            ContextAssemblyRequest(
                query="test",
                results=[
                    create_result(
                        chunk_id="large",
                        content=" ".join(["oversized"] * 100),
                        relative_path="large.py",
                        similarity=0.9,
                    ),
                    create_result(
                        chunk_id="small",
                        content="small relevant snippet",
                        relative_path="small.py",
                        similarity=0.8,
                    ),
                ],
            ),
        )

        overview = response.prompt.messages[1].content

        assert "small.py" in overview
        assert "large.py" not in overview

    def test_special_token_text_does_not_fail(
        self,
    ) -> None:
        """Source that mentions <|endoftext|> is ordinary text, not an error."""

        assembly = DefaultContextAssembly()

        response = assembly.assemble(
            ContextAssemblyRequest(
                query="test",
                results=[
                    create_result(
                        content="END = '<|endoftext|>'",
                    ),
                ],
            ),
        )

        context = response.prompt.messages[_CONTEXT_MSG_INDEX].content

        assert "<|endoftext|>" in context

    def test_repository_context_stays_within_token_budget(
        self,
    ) -> None:
        """Formatted repository context should respect the token budget."""

        max_tokens = 20
        assembly = DefaultContextAssembly(
            max_context_tokens=max_tokens,
        )

        response = assembly.assemble(
            ContextAssemblyRequest(
                query="test",
                results=[
                    create_result(
                        chunk_id="chunk-1",
                        content="def calculate_total(price, tax): return price + tax",
                        relative_path="src/calculator.py",
                        similarity=0.9,
                    ),
                ],
            ),
        )

        context = response.prompt.messages[_CONTEXT_MSG_INDEX].content

        assert assembly._count_tokens(code_only(context)) <= max_tokens

    def test_context_budget_with_multiple_files_and_chunks(
        self,
    ) -> None:
        """Multiple formatted file blocks must stay within the budget."""

        max_tokens = 40
        assembly = DefaultContextAssembly(
            max_context_tokens=max_tokens,
        )

        response = assembly.assemble(
            ContextAssemblyRequest(
                query="find calculation logic",
                results=[
                    create_result(
                        chunk_id="calc-1",
                        content="def calculate_total(price): return price",
                        relative_path="src/calculator.py",
                        start_line=1,
                        similarity=0.95,
                    ),
                    create_result(
                        chunk_id="calc-2",
                        content="def apply_tax(total, rate): return total * rate",
                        relative_path="src/calculator.py",
                        start_line=10,
                        similarity=0.90,
                    ),
                    create_result(
                        chunk_id="test-1",
                        content="def test_calculate_total(): assert calculate_total(5) == 5",
                        relative_path="tests/test_calculator.py",
                        start_line=1,
                        similarity=0.85,
                    ),
                ],
            ),
        )

        context = response.prompt.messages[_CONTEXT_MSG_INDEX].content

        assert assembly._count_tokens(code_only(context)) <= max_tokens

class TestLabelledExcerpts:
    """The code is shown as labelled excerpts, and labels cost no budget."""

    def test_excerpts_are_labelled_in_order(self) -> None:
        assembly = DefaultContextAssembly()
        long_body = "\n".join(f"line {i}" for i in range(20))

        response = assembly.assemble(
            ContextAssemblyRequest(
                query="test",
                results=[
                    create_result(chunk_id="a", content=long_body, relative_path="src/a.py", start_line=5, similarity=0.9),
                    create_result(chunk_id="b", content="b_only()", relative_path="src/b.py", start_line=3, similarity=0.8),
                ],
            ),
        )

        context = response.prompt.messages[_CONTEXT_MSG_INDEX].content
        excerpts = response.excerpts

        assert [e.label for e in excerpts] == ["E1", "E2", "E3"]
        assert [e.path for e in excerpts] == ["src/a.py", "src/a.py", "src/b.py"]
        assert (excerpts[0].start_line, excerpts[0].end_line) == (5, 16)
        assert (excerpts[2].start_line, excerpts[2].end_line) == (3, 3)
        positions = [context.index(f"[{e.label}]\n{e.text}") for e in excerpts]
        assert positions == sorted(positions)

    def test_paths_are_posix(self) -> None:
        # The platform's own separator: a backslash on Windows. On Linux a
        # backslash is part of a file name, so it must stay.
        native = str(Path("src", "deep", "a.py"))
        response = DefaultContextAssembly().assemble(
            ContextAssemblyRequest(
                query="test",
                results=[create_result(relative_path=native)],
            ),
        )

        assert [e.path for e in response.excerpts] == ["src/deep/a.py"]

    def test_labels_do_not_use_the_code_budget(self) -> None:
        results = [
            create_result(chunk_id="a", content="alpha()\nbeta()", relative_path="a.py", similarity=0.9),
            create_result(chunk_id="b", content="gamma()\ndelta()", relative_path="b.py", similarity=0.8),
        ]
        roomy = DefaultContextAssembly(max_context_tokens=10000).assemble(
            ContextAssemblyRequest(query="test", results=results),
        )
        unlabelled = code_only(roomy.prompt.messages[_CONTEXT_MSG_INDEX].content)
        exact = DefaultContextAssembly()._count_tokens(unlabelled)  # noqa: SLF001

        tight = DefaultContextAssembly(max_context_tokens=exact).assemble(
            ContextAssemblyRequest(query="test", results=results),
        )

        assert [e.path for e in tight.excerpts] == [e.path for e in roomy.excerpts]

    def test_blank_chunk_is_left_out(self) -> None:
        response = DefaultContextAssembly().assemble(
            ContextAssemblyRequest(
                query="test",
                results=[
                    create_result(chunk_id="blank", content="\n\n", relative_path="blank.py", similarity=0.9),
                    create_result(chunk_id="code", content="real()", relative_path="real.py", similarity=0.8),
                ],
            ),
        )

        assert [e.path for e in response.excerpts] == ["real.py"]
        assert "blank.py" not in response.prompt.messages[1].content

    def test_instruction_explains_the_labels(self) -> None:
        response = DefaultContextAssembly().assemble(
            ContextAssemblyRequest(query="test", results=[create_result()]),
        )

        assert (
            "- The code is split into excerpts, each starting with a label such as [E1]. "
            "End every sentence that names a file or code with the label of the excerpt it "
            "comes from, for example: `main` starts the server [E3]."
        ) in response.prompt.messages[0].content

    def test_context_ends_with_the_reminder(self) -> None:
        """Small models follow what they read last, so the request is repeated after the code."""

        response = DefaultContextAssembly().assemble(
            ContextAssemblyRequest(query="test", results=[create_result(content="last_line()")]),
        )

        assert response.prompt.messages[_CONTEXT_MSG_INDEX].content.endswith(
            "last_line()\n\nRemember: give the direct answer, then a full explanation that "
            "names every relevant file by path and every class and function involved. End "
            "every sentence that names a file or code with its excerpt label, such as [E3]."
        )

    def test_no_context_has_no_excerpts(self) -> None:
        response = DefaultContextAssembly().assemble(
            ContextAssemblyRequest(query="test", results=[]),
        )

        assert response.excerpts == []
