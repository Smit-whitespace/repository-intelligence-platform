"""Held-out search questions: never used to tune ranking.

``BENCHMARKS`` is the tuning set: ranking ideas are tried against it.
These questions were written before any tuning and cover areas the
tuning set does not, so a ranking change counts as an improvement only
if it does not make these worse. Do not edit them to fit a result.

    python -m eval --root <indexed project> --set holdout
"""

from eval.models import RetrievalTestCase

HOLDOUT_ORIGINAL_COUNT = 15
"""The questions up to here were answered by every run before Sprint 18; the
rest were added after, and a run reports the first 15 on their own so it
stays comparable with those runs."""

HOLDOUT: list[RetrievalTestCase] = [
    RetrievalTestCase(
        query="Where does the app keep the API token after signing in?",
        expected_file_paths=["frontend/src/stores/authStore.ts"],
        expected_concepts=["token storage", "sign-in"],
    ),
    RetrievalTestCase(
        query="How does the chat page stream an answer from the backend?",
        expected_file_paths=[
            "frontend/src/lib/sse/sseClient.ts",
            "frontend/src/features/chat/ChatPage.tsx",
        ],
        expected_concepts=["streaming", "server-sent events"],
    ),
    RetrievalTestCase(
        query="What does the screen look like when the app is not signed in?",
        expected_file_paths=["frontend/src/components/common/SignIn.tsx"],
        expected_concepts=["sign-in screen"],
    ),
    RetrievalTestCase(
        query="How does the Editing page show a proposal's diff and its apply button?",
        expected_file_paths=["frontend/src/features/editing/EditingPage.tsx"],
        expected_concepts=["diff view", "apply"],
    ),
    RetrievalTestCase(
        query="Which browser origins and Host headers is the API willing to accept?",
        expected_file_paths=["backend/app/main.py"],
        expected_concepts=["CORS", "trusted hosts"],
    ),
    RetrievalTestCase(
        query="How is the thinking of reasoning models turned off for Ollama?",
        expected_file_paths=[
            "backend/app/chat/ollama_provider.py",
            "backend/app/llm/config.py",
        ],
        expected_concepts=["think", "Ollama"],
    ),
    RetrievalTestCase(
        query="What stops two processes from indexing the same project at once?",
        expected_file_paths=["backend/app/indexing/lock.py"],
        expected_concepts=["file lock", "concurrent indexing"],
    ),
    RetrievalTestCase(
        query="How are files restored when an applied edit is rolled back?",
        expected_file_paths=["backend/app/editing/change_applier.py"],
        expected_concepts=["rollback", "restore", "snapshot"],
    ),
    RetrievalTestCase(
        query="Why does text search sometimes say its results were cut off?",
        expected_file_paths=["backend/app/workspace/service.py"],
        expected_concepts=["truncation", "time budget", "long lines"],
    ),
    RetrievalTestCase(
        query="How does a running MCP server notice that the model configuration changed?",
        expected_file_paths=[
            "backend/app/dependencies/providers.py",
            "backend/app/mcp_server/__main__.py",
        ],
        expected_concepts=["configuration refresh", "file stamp"],
    ),
    RetrievalTestCase(
        query="How does the index record which embedding model built it?",
        expected_file_paths=[
            "backend/app/indexing/indexer.py",
            "backend/app/indexing/chroma_store.py",
        ],
        expected_concepts=["embedding stamp", "compatibility"],
    ),
    RetrievalTestCase(
        query="How are Python files split into chunks by function and class?",
        expected_file_paths=["backend/app/repository/python_ast_algorithm.py"],
        expected_concepts=["AST", "decorators", "module statements"],
    ),
    RetrievalTestCase(
        query="What keeps a project's creation date when it is opened again?",
        expected_file_paths=["backend/app/projects/service.py"],
        expected_concepts=["created_at", "reopen"],
    ),
    RetrievalTestCase(
        query="How is an edit rejected if the file changed after it was proposed?",
        expected_file_paths=[
            "backend/app/editing/change_applier.py",
            "backend/app/editing/proposal_service.py",
        ],
        expected_concepts=["conflict", "stale edit"],
    ),
    RetrievalTestCase(
        query="How does the backend print a sign-in link at startup?",
        expected_file_paths=[
            "backend/app/main.py",
            "backend/app/core/security/api_token.py",
        ],
        expected_concepts=["sign-in link", "startup"],
    ),
    RetrievalTestCase(
        query="What happens to a commit when RIP's own check cannot run?",
        expected_file_paths=["backend/app/review/hook.py"],
        expected_concepts=["pre-commit hook", "exit status", "commit allowed"],
    ),
    RetrievalTestCase(
        query="How does the staged-change check read what is about to be committed without opening secret files?",
        expected_file_paths=["backend/app/review/git.py"],
        expected_concepts=["staged diff", "secret files", "never read"],
    ),
    RetrievalTestCase(
        query="Which file names does RIP treat as holding credentials?",
        expected_file_paths=["backend/app/core/security/secret_files.py"],
        expected_concepts=["file name", "env files", "template"],
    ),
    RetrievalTestCase(
        query="How can a developer accept a finding from the commit check with a comment?",
        expected_file_paths=["backend/app/review/acceptance.py"],
        expected_concepts=["note", "reason", "rip accepted"],
    ),
    RetrievalTestCase(
        query="How does the commit check notice a skipped test or an assertion that cannot fail?",
        expected_file_paths=["backend/app/review/weakening.py"],
        expected_concepts=["skipped test", "assertion", "noqa"],
    ),
    RetrievalTestCase(
        query="Why does the commit check ignore minified output and very long lines?",
        expected_file_paths=["backend/app/review/paths.py"],
        expected_concepts=["generated files", "long lines", "minified"],
    ),
    RetrievalTestCase(
        query="How does the commit check combine its findings into one report that can block?",
        expected_file_paths=["backend/app/review/engine.py"],
        expected_concepts=["staged", "report", "block"],
    ),
    RetrievalTestCase(
        query="How does Settings find the latest saved accuracy results?",
        expected_file_paths=["backend/app/system/eval_runs.py"],
        expected_concepts=["saved run", "newest", "kind"],
    ),
    RetrievalTestCase(
        query="What command does RIP give for connecting Claude Code to a repository?",
        expected_file_paths=["backend/app/system/mcp_connection.py"],
        expected_concepts=["claude mcp add", "json", "stdio"],
    ),
    RetrievalTestCase(
        query="Where is the chosen chat and embedding model saved, and what if that file is broken?",
        expected_file_paths=["backend/app/llm/store.py"],
        expected_concepts=["models json", "per user", "invalid"],
    ),
    RetrievalTestCase(
        query="Can settings still be given with the project's old environment variable prefix?",
        expected_file_paths=["backend/app/core/config/provider.py"],
        expected_concepts=["LOC", "warning", "rename"],
    ),
    RetrievalTestCase(
        query="How does RIP avoid hashing every file again each time it checks whether the index is out of date?",
        expected_file_paths=["backend/app/indexing/freshness.py"],
        expected_concepts=["hash cache", "size"],
    ),
    RetrievalTestCase(
        query="How can I make the repository scan run again instead of returning the saved result?",
        expected_file_paths=["backend/app/api/routes/repository.py"],
        expected_concepts=["refresh", "cache", "unchanged"],
    ),
    RetrievalTestCase(
        query="How is a per-user secret file created so that two processes end up with the same secret?",
        expected_file_paths=["backend/app/core/storage/secret_file.py"],
        expected_concepts=["owner only", "0600", "same secret"],
    ),
    RetrievalTestCase(
        query="Which folders do the repository tools refuse to read or write, and why?",
        expected_file_paths=["backend/app/core/storage/locations.py"],
        expected_concepts=["git", "hooks", "case"],
    ),
    RetrievalTestCase(
        query="How does the app remember which colour theme was picked?",
        expected_file_paths=["frontend/src/stores/themeStore.ts"],
        expected_concepts=["zustand", "light", "dark"],
    ),
    RetrievalTestCase(
        query="How does a chosen theme get applied to the whole page?",
        expected_file_paths=["frontend/src/app/providers/ThemeProvider.tsx"],
        expected_concepts=["data theme", "dark", "root"],
    ),
    RetrievalTestCase(
        query="How does the system theme follow the operating system's dark mode?",
        expected_file_paths=[
            "frontend/src/theme/useResolvedTheme.ts",
            "frontend/src/theme/resolveTheme.ts",
        ],
        expected_concepts=["prefers color scheme", "system"],
    ),
    RetrievalTestCase(
        query="How does the top bar let me switch between projects I opened before?",
        expected_file_paths=["frontend/src/components/layout/ProjectSwitcher.tsx"],
        expected_concepts=["missing", "escape"],
    ),
    RetrievalTestCase(
        query="How are recently opened projects remembered, and when are two folder paths the same project?",
        expected_file_paths=["frontend/src/stores/recentProjectsStore.ts"],
        expected_concepts=["drive", "case"],
    ),
    RetrievalTestCase(
        query="How does the code panel load a very long file?",
        expected_file_paths=["frontend/src/features/code/fileWindow.ts"],
        expected_concepts=["window", "next", "previous"],
    ),
    RetrievalTestCase(
        query="How is the link that opens a file in the editor built?",
        expected_file_paths=["frontend/src/features/code/vscodeLink.ts"],
        expected_concepts=["vscode", "percent", "path"],
    ),
    RetrievalTestCase(
        query="How does the test that forbids hard-coded colours decide what counts as one?",
        expected_file_paths=["frontend/src/test/colourGuard.ts"],
        expected_concepts=["hex", "tailwind", "gradient"],
    ),
    RetrievalTestCase(
        query="What does the user see when a backend request fails?",
        expected_file_paths=[
            "frontend/src/components/common/ApiErrorState.tsx",
            "frontend/src/lib/api/errors.ts",
        ],
        expected_concepts=["detail", "status", "request failed"],
    ),
    RetrievalTestCase(
        query="How is a validation command typed in the Editing page split into arguments?",
        expected_file_paths=["frontend/src/features/editing/commandLine.ts"],
        expected_concepts=["quotes", "argument", "shell"],
    ),
    RetrievalTestCase(
        query="What does the user see instead of a blank page when a screen crashes?",
        expected_file_paths=["frontend/src/components/common/ErrorBoundary.tsx"],
        expected_concepts=["error", "refresh", "something went wrong"],
    ),
    RetrievalTestCase(
        query="How do the pop-up notifications get the look of the current theme?",
        expected_file_paths=["frontend/src/app/providers/AppToaster.tsx"],
        expected_concepts=["toast", "unstyled", "dark"],
    ),
    RetrievalTestCase(
        query="How does the Settings page let me copy the setup for connecting an agent to the open project?",
        expected_file_paths=[
            "frontend/src/features/settings/McpSection.tsx",
            "frontend/src/components/ui/CopyBlock.tsx",
        ],
        expected_concepts=["clipboard", "command", "copied"],
    ),
    RetrievalTestCase(
        query="How does the Settings page present the scores of saved accuracy runs?",
        expected_file_paths=["frontend/src/features/settings/AccuracySection.tsx"],
        expected_concepts=["metric", "percent", "retrieval"],
    ),
    RetrievalTestCase(
        query="How does the app work out which line to open a changed file at from a proposal's diff?",
        expected_file_paths=["frontend/src/features/editing/firstChangedLine.ts"],
        expected_concepts=["hunk", "header", "first"],
    ),
    RetrievalTestCase(
        query="What does the Projects page show for a recent project whose folder is gone?",
        expected_file_paths=["frontend/src/features/projects/ProjectsPage.tsx"],
        expected_concepts=["missing", "disabled", "remove"],
    ),
    RetrievalTestCase(
        query="How does the API decide which HTTP status an error becomes?",
        expected_file_paths=["backend/app/api/exception_handlers.py"],
        expected_concepts=["exception", "subclass", "detail"],
    ),
    RetrievalTestCase(
        query="How does an error reach the browser when an answer has already started streaming?",
        expected_file_paths=["backend/app/api/routes/chat.py"],
        expected_concepts=["error event", "status", "server sent"],
    ),
    RetrievalTestCase(
        query="How are Python classes and functions found by name, and when is a file parsed again?",
        expected_file_paths=["backend/app/workspace/symbols.py"],
        expected_concepts=["ast", "cache", "modification time"],
    ),
    RetrievalTestCase(
        query="How does the commit check tell a real key from a made-up placeholder?",
        expected_file_paths=["backend/app/review/values.py"],
        expected_concepts=["placeholder", "shape", "pattern"],
    ),
    RetrievalTestCase(
        query="How does each project get its own vector database, and what happens before it is indexed?",
        expected_file_paths=["backend/app/indexing/store_resolver.py"],
        expected_concepts=["project root", "cached", "none"],
    ),
    RetrievalTestCase(
        query="How does the commit check understand renamed, deleted and binary files in git's output?",
        expected_file_paths=["backend/app/review/diff.py"],
        expected_concepts=["hunk", "rename", "binary"],
    ),
]

HOLDOUT_SPRINT_20: frozenset[str] = frozenset(
    {
        "What does the user see instead of a blank page when a screen crashes?",
        "How do the pop-up notifications get the look of the current theme?",
        "How does the Settings page let me copy the setup for connecting an agent to the open project?",
        "How does the Settings page present the scores of saved accuracy runs?",
        "How does the app work out which line to open a changed file at from a proposal's diff?",
        "What does the Projects page show for a recent project whose folder is gone?",
        "How does the API decide which HTTP status an error becomes?",
        "How does an error reach the browser when an answer has already started streaming?",
        "How are Python classes and functions found by name, and when is a file parsed again?",
        "How does the commit check tell a real key from a made-up placeholder?",
        "How does each project get its own vector database, and what happens before it is indexed?",
        "How does the commit check understand renamed, deleted and binary files in git's output?",
    },
)
"""The questions added in Sprint 20, written before any search was run on
them. Report them apart: the 40 before them have been looked at since."""

__all__ = [
    "HOLDOUT",
    "HOLDOUT_ORIGINAL_COUNT",
    "HOLDOUT_SPRINT_20",
]
