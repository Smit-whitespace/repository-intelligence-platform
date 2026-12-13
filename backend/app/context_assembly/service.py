"""Default Context Assembly implementation."""

from collections import defaultdict

from app.chat.models import (
    ChatMessage,
    ChatPrompt,
    ChatRole,
)
from app.context_assembly.models import (
    ContextAssemblyRequest,
    ContextAssemblyResponse,
)
from app.context_assembly.providers import (
    ContextAssembly,
)
from app.citations.excerpts import split_excerpts
from app.citations.models import Excerpt
from app.core.tokens import count_tokens

# Chosen by measurement (Sprint 14): against the previous rules-only
# instruction, it raised answer coverage from 34% to 46% on the tuning
# questions and from 31% to 43% on the held-out ones, without inventing more
# names. Sprint 18 added the citation lines and the reminder after the code;
# they cost about 5 points of held-out coverage, all of it files that are now
# cited instead of named in the text. Change either only with
# `python -m eval.answers` before and after; see "Measuring Answer Quality" in
# docs/architecture/backend/chat.md.
_INSTRUCTION_WITH_CONTEXT = (
    "You are a repository-aware coding assistant. Answer the question from "
    "the repository context below.\n\n"
    "How to answer:\n"
    "- Start with a direct answer in one or two sentences.\n"
    "- Then explain how it works: walk through the relevant code in order, "
    "naming the files (by path), classes and functions involved and how they "
    "call or depend on each other.\n"
    "- Where the context shows why the code is built this way (comments, "
    "docstrings, checks, error handling), explain the reason.\n"
    "- Wrap file paths and code names in backticks.\n"
    "- The code is split into excerpts, each starting with a label such as [E1]. "
    "End every sentence that names a file or code with the label of the excerpt "
    "it comes from, for example: `main` starts the server [E3].\n\n"
    "Rules:\n"
    "- Answer using ONLY the repository context provided below.\n"
    "- If the context does not contain enough evidence to answer the "
    "question, say: \"I couldn't find enough evidence in the indexed "
    'repository to answer this question accurately."\n'
    "- Never fabricate files, functions, classes, or APIs.\n"
    "- Do not reference files or code that are not in the context."
)

# Repeated after the code, because small models follow what they read last.
# Not counted in the code budget.
_REMINDER = (
    "\n\nRemember: give the direct answer, then a full explanation that names "
    "every relevant file by path and every class and function involved. End "
    "every sentence that names a file or code with its excerpt label, such as "
    "[E3]."
)

_INSTRUCTION_WITHOUT_CONTEXT = (
    "You are a repository-aware coding assistant.\n\n"
    "No repository context is available for this query.\n"
    "Clearly distinguish between:\n"
    "- What you know from general knowledge\n"
    "- What you would expect to find in the repository\n\n"
    "Do not claim specific files, functions, classes, or APIs exist "
    "unless you are certain. Never fabricate code."
)


class DefaultContextAssembly(
    ContextAssembly,
):
    """Default implementation of Context Assembly.

    Parameters
    ----------
    max_context_tokens:
        Maximum tokens for repository context content
        (excluding system message and user query). Default 4000: at 2000,
        6 of 34 evaluation questions lost retrieved code, and those answers
        covered 47% of what they should instead of 34%.
    min_similarity:
        Minimum heuristic ranking score to include a result.
        Results below this threshold are considered noise. Default 0.3.
        This is not a calibrated similarity — see ``SearchResult.similarity_score``.
    """

    def __init__(
        self,
        max_context_tokens: int = 4000,
        min_similarity: float = 0.3,
    ) -> None:
        self._max_context_tokens = max_context_tokens
        self._min_similarity = min_similarity

    def _count_tokens(
        self,
        text: str,
    ) -> int:
        """Count tokens in text."""

        return count_tokens(
            text,
        )

    def _build_context_overview(
        self,
        sorted_groups: list[list],
    ) -> str:
        """Build a summary of files and their relevance levels."""

        lines: list[str] = []
        for group in sorted_groups:
            path = group[0].metadata.relative_path
            max_score = max(r.similarity_score for r in group)
            lines.append(f"- {path} (relevance: {max_score:.2f})")
        return "\n".join(lines)

    def assemble(
        self,
        request: ContextAssemblyRequest,
    ) -> ContextAssemblyResponse:
        """Assemble repository context into a chat prompt."""

        results = list(request.results)

        # Filter low-similarity noise
        results = [r for r in results if r.similarity_score >= self._min_similarity]

        # Deduplicate by exact content match
        seen: set[str] = set()
        deduped: list = []
        for r in results:
            if r.content not in seen:
                seen.add(r.content)
                deduped.append(r)
        results = deduped

        if not results:
            return ContextAssemblyResponse(
                prompt=ChatPrompt(
                    messages=[
                        ChatMessage(
                            role=ChatRole.SYSTEM,
                            content=_INSTRUCTION_WITHOUT_CONTEXT,
                        ),
                        ChatMessage(
                            role=ChatRole.USER,
                            content=request.query,
                        ),
                    ],
                ),
            )

        # Group by file path, sort chunks within file by start_line
        groups: dict[str, list] = defaultdict(list)
        for r in results:
            groups[str(r.metadata.relative_path)].append(r)
        for group in groups.values():
            group.sort(key=lambda r: r.boundary.start_line)

        # Sort groups by best relevance score (most relevant file first)
        sorted_groups = sorted(
            groups.values(),
            key=lambda g: max(r.similarity_score for r in g),
            reverse=True,
        )

        # Build formatted blocks within the token budget
        included: list[tuple[list, list]] = []
        total_tokens = 0

        for group in sorted_groups:
            file_path = group[0].metadata.relative_path
            contents: list[str] = []
            chosen: list = []
            group_tokens = 0
            for r in group:
                content_token_count = self._count_tokens(
                    r.content,
                )
                if (
                    total_tokens + group_tokens + content_token_count
                    > self._max_context_tokens
                ):
                    break
                contents.append(r.content)
                chosen.append(r)
                group_tokens += content_token_count

            if not contents:
                continue

            block = f"File: {file_path}\n\n" + "\n\n".join(contents)
            block_token_count = self._count_tokens(
                block,
            )

            if total_tokens + block_token_count > self._max_context_tokens:
                break

            included.append((group, chosen))
            total_tokens += block_token_count

        # Labels are added only now, so they never count against the code budget.
        blocks: list[str] = []
        shown_groups: list[list] = []
        excerpts: list[Excerpt] = []
        for group, chosen in included:
            file_path = group[0].metadata.relative_path
            rendered: list[str] = []
            for r in chosen:
                for piece in split_excerpts(r.content, r.boundary.start_line):
                    label = f"E{len(excerpts) + 1}"
                    excerpts.append(
                        Excerpt(
                            label=label,
                            path=file_path.as_posix(),
                            start_line=piece.start_line,
                            end_line=piece.end_line,
                            text=piece.text,
                        )
                    )
                    rendered.append(f"[{label}]\n{piece.shown}")
            if rendered:
                blocks.append(f"File: {file_path}\n\n" + "\n\n".join(rendered))
                shown_groups.append(group)

        # The overview names only files whose code made it into the context,
        # so the model is not told about files it cannot see.
        overview = self._build_context_overview(shown_groups)
        repository_context = "\n\n".join(blocks)

        prompt = ChatPrompt(
            messages=[
                ChatMessage(
                    role=ChatRole.SYSTEM,
                    content=_INSTRUCTION_WITH_CONTEXT,
                ),
                ChatMessage(
                    role=ChatRole.SYSTEM,
                    content=f"Context overview:\n{overview}",
                ),
                ChatMessage(
                    role=ChatRole.SYSTEM,
                    content=repository_context + _REMINDER,
                ),
                ChatMessage(
                    role=ChatRole.USER,
                    content=request.query,
                ),
            ],
        )

        return ContextAssemblyResponse(
            prompt=prompt,
            excerpts=excerpts,
        )
