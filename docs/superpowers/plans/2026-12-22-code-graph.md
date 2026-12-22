# Code Graph, Import Rules and Keys Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** RIP shows what a staged change may have broken, enforces written import rules, flags keys in ordinary files, and shows what uses a file, for Python and TypeScript.

**Architecture:** A new package `backend/app/graph/` reads source text into definitions, imports and uses. Its light half (readers, import resolver, rules) uses the standard library and, for TypeScript only, `tree-sitter`, so the commit hook can load it. Its full half joins the readings into an immutable snapshot that review, the API, MCP and the Graph tab ask questions of. Commands read only git's index; the app and MCP read through `RepositoryWorkspace`.

**Tech Stack:** Python 3.12 (`ast`, `tomllib`), `tree-sitter==0.27.0`, `tree-sitter-typescript==0.23.2`, Pydantic, FastAPI, React, TypeScript, Vitest.

**Spec:** `docs/superpowers/specs/2026-12-22-code-graph-design.md`

## Global Constraints

- A staged secret file blocks the commit, whatever else fails. Secret-like files are never read.
- `rip review --staged` never loads `pydantic`, `pathspec`, `chromadb`, `fastapi`, `ollama` or `tiktoken`. It loads `tree_sitter` only to read a TypeScript or JavaScript file.
- `graph` may import `app.core` and `app.repository` only. Its light files may import only the standard library, `app.core.security.secret_files`, each other, and `tree_sitter` inside a function.
- Every list of uses ends with the sentence in `graph/wording.py`: `This list may be incomplete: RIP cannot follow every call.` No surface says that nothing uses something.
- Impact and RIP-G1 never block. Impact never changes the exit code.
- Impact output holds names, paths and lines, never code.
- Text that reaches a terminal goes through `terminal_text`; JSON through `safe_text`.
- No project code or configuration is ever run.
- Exit code of `rip review --staged`: 1 if anything blocks, else 2 if a check did not run, else 0.
- Existing response fields keep their names and meaning. New dependencies: the two above and no others.
- Plain English in user-facing text. Fake keys in tests are built at run time (`"AIza" + "a1B2" * 9`), never written whole.
- Test commands run from `backend/` with `uv run --no-sync python -m pytest … -q`; also `python -m mypy app eval` and `ruff check .`. Frontend: `npm run typecheck && npm run lint && npm test`.

## Review Focus

1. A repository with no commit yet: the review, the rules and impact work, and everything counts as new. (Tasks 5, 8, 13)
2. A file with syntax this Python can't parse, or that isn't UTF-8: named as not read, never a crash or a silent pass. (Tasks 4, 5, 8)
3. A project that isn't a git repository: the Graph tab still works; Review says what it says today. (Task 15)
4. A project too large to read in 15 seconds: a partial answer that says how many files are missing, then the full one. (Task 11)
5. A file staged in part, with more edits in the editor: the answer is about the staged version. (Tasks 5, 13)

## Where this plan settles the design

- **Commands read only the index,** through git. The design allowed them a small working-copy reader; none is needed, so ADR-0024 keeps its rule. One exception: `rip boundaries` reads `rip-rules.toml` itself from the working copy, so the file `--init` writes can be tried before it is staged.
- **Two plain maps of path to text,** `HEAD` and index, replace the design's base plus overlay: impact never looks at the working copy, so nothing needs laying over it.
- **Readings are cached by content hash,** not by time and size, so a cached reading can't be stale.
- **"Fixed in your working copy"** is worked out from `git diff` (index against working copy), so no working file is opened.
- **Changed props of a React component** are not a changed call; they count as "changed inside". Documented.

## File structure

| File | Responsibility |
|---|---|
| `backend/app/graph/syntax.py` | Data types of one read file |
| `backend/app/graph/python_reader.py`, `typescript_reader.py` | Text to `FileSyntax` |
| `backend/app/graph/aliases.py`, `resolver.py` | An import to a file of the project |
| `backend/app/graph/rules.py` | `rip-rules.toml`: parse, match, compare |
| `backend/app/graph/python_uses.py`, `typescript_uses.py` | Who uses which definition |
| `backend/app/graph/snapshot.py` | The joined, immutable graph |
| `backend/app/graph/service.py` | Building, caching and time limits for the app and MCP |
| `backend/app/graph/impact.py` | What a change may have broken |
| `backend/app/graph/views.py`, `wording.py` | Pydantic answers; fixed sentences |
| `backend/app/review/index_files.py` | Tracked paths and contents from git |
| `backend/app/review/keys.py`, `import_rules.py`, `removed_names.py`, `impact.py` | RIP-S4; B1 to B3; G1; impact for staged changes |
| `backend/eval/graph/` | Comparison with mypy and the TypeScript compiler |
| `frontend/src/features/code/GraphView.tsx`, `features/review/Impact.tsx` | Graph tab; impact on the Review page |

Work on a new branch `sprint-20-code-graph` from `sprint-19-model-review`.

---

### Task 1: A staged secret file always blocks

**Files:** Modify `backend/app/review/git.py`, `engine.py`, `report.py`, `hook.py`, `backend/app/cli.py`, `backend/app/review/opinion/change.py` (caller of `staged_diff`), `frontend/src/types/api.ts`, `frontend/src/features/review/ReviewPage.tsx`, `docs/architecture/backend/review.md`. Test `backend/tests/review/test_engine.py`, `test_git.py`, `test_cli.py`, `test_hook.py`, `frontend/src/features/review/ReviewPage.test.tsx`.

**Interfaces — produces:**

```python
# report.py
@dataclass(frozen=True)
class NotRun: check: str; reason: str          # reason: an exception type's name or a fixed sentence
# ReviewReport gains: not_run: tuple[NotRun, ...] = ()   and exit_code: 1 / 2 / 0 as in Global Constraints

# engine.py
SKIPPED_FOR_SECRET = "a staged secret file already blocks this commit"
def run_check(name: str, check: Callable[[], list[Finding]], not_run: list[NotRun]) -> list[Finding]

# git.py
def staged_diff(repo: Path, staged: list[StagedPath], context: int = 3) -> str   # leaves out secret paths itself
```

**Rules**
- `review_staged` calls `list_staged`, then `check_secret_files`, before any other git call. After that, no exception leaves it: a failed step adds a `NotRun` and the report holds what was found.
- Check names shown: `secrets in tests`, `example files`, `weakened tests and errors`, `acceptance notes`, `file counts`, `reading the change`.
- `cli._run`: if rendering or writing the report raises and `report.exit_code == 1`, write each RIP-S3 path (through `terminal_text`) to stderr and return 1. The same holds if stderr fails too.
- `staged_diff`: up to 20,000 characters of `:(exclude,literal)` arguments, as today. Beyond that, ask in batches of `:(literal)` allowed paths, each batch at most 20,000 characters. Paths joined by a rename or copy (`old_path`) stay in one batch.
- `run_git`: a `FileNotFoundError` with `winerror == 206` raises `GitError("the git command was too long")`.
- Hook text for a status that is not 0, 1 or 3: `RIP could not finish every check (exit status $status)`.
- Text report, after the findings: `Did not run: <check> (<reason>)`, one line each. JSON: `"not_run": [{"check", "reason"}]`. The page shows them in a warning panel above the finding count.

- [ ] **Step 1: Write the failing tests**

```python
@pytest.mark.parametrize("target", [
    "staged_diff", "parse_diff", "_example_values", "check_weakening", "parse_notes", "_file_counts",
])
def test_secret_file_blocks_when_a_later_step_crashes(repo, stage, monkeypatch, target):
    stage({".env": "A=1\n", "a.py": "x = 1\n"})
    monkeypatch.setattr(engine, target, _raise(RuntimeError("boom")))
    report = engine.review_staged(repo, block=False, accept_reviewed=False)
    assert report.exit_code == 1
    assert [f.finding.check_id for f in report.findings if f.blocks] == ["RIP-S3"]
    assert report.not_run and "boom" not in render_text(report) + render_json(report)

def test_a_crashed_check_is_not_a_pass(repo, stage, monkeypatch):   # no secret staged
    ...  # check_weakening raises: exit_code == 2 with block False and True; RIP-S1 is still found

def test_many_staged_secret_files_block(repo):   # 1,000 certs/areaNNNN/server.pem, one `git add .`
    ...  # exit code 1; a staged a.py with "except Exception:\n    pass" still gives RIP-E2

def test_batches_keep_renames_together(repo, stage): ...            # old_path is set in the parsed diff
```

  In `test_cli.py`: `render_text` raising, and `sys.stdout.buffer.write` raising, each give exit 1 with `.env` staged. In `test_hook.py`: run the real hook script with `.env` staged and `check_weakening` replaced by a crash (through a wrapper interpreter script); the commit is refused. In the page test: `not_run` shows its text before the count.
- [ ] **Step 2: Run them and see them fail** (`tests/review -q`; the page test with `npm test -- ReviewPage`).
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run the backend review tests, mypy, ruff and the frontend checks.** All pass.
- [ ] **Step 5: Commit** `fix(review): a staged secret file blocks even when another check fails`

### Task 2: Questions, dependency map and the early test for answers

**Files:** Modify `docs/reference/dependency-map.md`, `backend/eval/benchmarks.py`, `backend/eval/holdout.py`, `backend/tests/eval/test_benchmarks.py`. Create `.eval-runs/sprint-20/early.py`, `.eval-runs/sprint-20/RESULT.md` (both git-ignored), `docs/sprints/sprint-20.md` (from the template; it grows with each task).

- [ ] **Step 1: Correct the dependency map** from the real imports: Context Assembly uses Chat models, Citations, Indexing's retrieval models and Core; Repository uses Core; add Workspace, Citations, Review, LLM and Graph. "Chat never indexes" names `indexer.py` and `service.py`, not the folder.
- [ ] **Step 2: Write the questions before any search is run on them:** 10 frontend questions in `BENCHMARKS`, 12 in `HOLDOUT` (6 frontend, 6 backend). Same fields as their neighbours; every expected file exists in `.eval-runs/sprint-18/snapshot`. The new held-out ones carry a marker so they can be reported apart (`HOLDOUT_SPRINT_20: frozenset[str]` of their queries).
- [ ] **Step 3: Commit both before step 4:** `docs: the dependency map matches the code`, then `test(eval): add frontend and new held-out questions`.
- [ ] **Step 4: Write `early.py`,** using `.eval-runs/sprint-20/prototypes/pg.py` (level 3) and `tg.py` for definitions. Pass the snapshot path with backslashes: the index stores it that way, and a forward-slash path silently finds nothing. Check first that no question retrieves zero results. Four contexts per tuning question: today's; budget 5,000; next search results in the space left; graph definitions in the space left. Print, per context, expected files shown and expected files lost against today's. If the prototypes can't handle the frontend questions, move steps 4 to 7 to after Task 12.
- [ ] **Step 5: Decide part 1.** Continue only if the graph shows at least 3 more expected files than the best other version and loses at most 1. Otherwise go to step 7.
- [ ] **Step 6: Part 2,** on `qwen3:8b`, only the questions whose context changed: today's, best other and graph, twice each. A fresh judge sees shuffled pairs without knowing which is which. Continue only if the graph wins more often than it loses against both.
- [ ] **Step 7: Record the numbers and the decision** in `RESULT.md` and `docs/sprints/sprint-20.md`. If it stopped, Task 17 is dropped. Tell the owner either way. Commit the docs.

### Task 3: Key check (RIP-S4)

**Files:** Create `backend/app/review/keys.py`, `backend/tests/review/test_keys.py`. Modify `values.py`, `acceptance.py`, `engine.py`, `models.py`, `report.py`, `help_text.py`, `backend/eval/review/planted.py`, `frontend/src/features/review/ReviewPage.tsx`, `docs/architecture/backend/review.md`.

**Interfaces — produces:**

```python
def check_ordinary_keys(files: list[FileDiff]) -> list[Finding]        # keys.py
# models.Finding gains: accept_without_note: bool = False
```

**Rules**
- Added to `_CREDENTIAL_SHAPES` (so S1, S2 and masking get them): `AIza[0-9A-Za-z_-]{35}`, `[sr]k_live_[A-Za-z0-9]{20,}`, `glpat-[A-Za-z0-9_-]{20,}`.
- S4 looks at every added line of a text file that is not a test, an example file or excluded by path. Generated files and lines over 1,000 characters are included.
- Skipped: a token for which `is_placeholder(token)`; an `sk-` token without both a digit and a capital letter; a `-----BEGIN … PRIVATE KEY-----` header not followed by at least 40 characters of `A-Za-z0-9+/=` (ignoring quotes, spaces and `\n`) on the same or the next added line.
- Message: `looks like a real key or token: <mask_value>. Move it to an environment variable. If it was ever pushed, replace the key.` For `AIza`, add: `Firebase web keys look the same and are public by design.`
- `accept_without_note` is true for `.json`, `.ipynb`, `.csv`. Such a finding does not block when `accept_reviewed` is true, and is still listed.
- In files `_checks_examine` rejects, notes are read only to match RIP-S4 and (Task 8) RIP-B1. Unmatched and invalid notes there are ignored.
- `KNOWN_IDS` gains `RIP-S4`, `RIP-B1`, `RIP-B2`, `RIP-B3`, `RIP-G1`.
- "Not checked" for unknown languages, generated files and long lines becomes "Checked for keys only", in text and on the page. Binary files stay "Not checked". JSON keys keep their names.

- [ ] **Step 1: Failing tests:** each of the ten shapes is found in `config.py`, `config/app.yaml` and `settings.json`; the three new ones also give RIP-S1 in a test file and RIP-S2 in `.env.example`, and `safe_text` and the model prompt (`mask_hunk`) hide them; `sk-folding-cube-container-large`, `"-----BEGIN PRIVATE KEY-----" in text` and a token containing `example` give nothing, while a real-looking token on a line commented `# example` is found; a key in `dist/app.min.js` and in a 1,500-character line is found; under `--block`, a note accepts it in YAML, `accept_reviewed` alone in JSON; `docs/architecture/backend/review.md` staged as it is gives no finding.
- [ ] **Step 2: See them fail. Step 3: Implement. Step 4: Review tests, mypy, ruff, frontend checks.**
- [ ] **Step 5: Measure:** `python -m eval.review --history-repo .. --external eval/review/external`. No false alarm in history, at most 1 in the external diffs, planted recall 1.000. If it misses, take RIP-S4 out and record it. The Sprint 16 numbers for the other checks do not change.
- [ ] **Step 6: Commit** `feat(review): flag known key formats in ordinary files (RIP-S4)`

### Task 4: Reading Python

**Files:** Create `backend/app/graph/__init__.py` (empty), `syntax.py`, `python_reader.py`, `backend/tests/graph/__init__.py`, `test_python_reader.py`. Modify `backend/app/workspace/symbols.py` (converts `Definition` to `Symbol`, leaving out `value`; `Unreadable` becomes its `None`; the workspace tests stay unchanged).

**Interfaces — produces:**

```python
# syntax.py — frozen dataclasses, standard library only
@dataclass(frozen=True)
class Parameter: name: str; kind: Literal["positional", "keyword", "args", "kwargs"]; required: bool

@dataclass(frozen=True)
class Definition:
    name: str                      # "chat"
    qualified_name: str            # "ChatService.chat"
    kind: Literal["class", "function", "method", "value"]
    line: int; end_line: int       # decorators included
    parameters: tuple[Parameter, ...] | None    # None for classes and values; self/cls left out
    is_async: bool = False
    called_by: str | None = None   # "@router.post" for a decorator written as obj.name(...)

@dataclass(frozen=True)
class ImportRef:
    module: str                    # "app.chat.models", "../lib/x"
    level: int                     # leading dots; 0 in TypeScript
    name: str | None               # imported name; None for a whole module; "*" for all; "default"
    alias: str | None
    line: int; end_line: int
    is_reexport: bool = False      # TypeScript `export … from`

@dataclass(frozen=True)
class FileSyntax:
    path: str; language: Literal["python", "typescript"]
    definitions: tuple[Definition, ...]; imports: tuple[ImportRef, ...]
    module_uses: tuple[tuple[str, int], ...]    # ("indexing.indexer.X", line): dotted use of an imported module
    exports: tuple[tuple[str, str], ...] = ()   # TypeScript: (exported name, name in this file)
    partly_read: bool = False

class Unreadable(Exception): ...   # .reason: a fixed sentence

# python_reader.py
def read_python(path: str, text: str) -> FileSyntax
```

**Rules:** definitions as `find_symbols` finds them today (inside `if`, `try`, `with`; not inside functions), plus top-level assignments as `value`. Imports anywhere in the file, `TYPE_CHECKING` included. `importlib.import_module("a.b")` and `__import__("a.b")` with a fixed string are imports with `name=None`. A `SyntaxError` or `ValueError` raises `Unreadable("syntax this Python cannot read")`.

- [ ] **Step 1: Failing tests:** parameters of `def f(a, /, b=1, *, c, d=2, **k)`; a method leaves out `self`, a `@classmethod` leaves out `cls`, a `@staticmethod` keeps all; a decorated route has `called_by == "@router.post"` and its line is the decorator's; a parenthesised import over three lines gives one `ImportRef` per name with that name's line and the statement's `end_line`; relative levels; `import a.b as c`; an import in a function; both dynamic forms; `from app import indexing` then `indexing.indexer.X()` gives the module use; `except ValueError, TypeError:` raises `Unreadable`; CRLF text keeps line numbers.
- [ ] **Step 2: See them fail. Step 3: Implement. Step 4:** `tests/graph tests/workspace`, mypy, ruff.
- [ ] **Step 5: Commit** `feat(graph): read definitions and imports from Python`

### Task 5: Files from git's index

**Files:** Create `backend/app/review/index_files.py`, `backend/tests/review/test_index_files.py`. Modify `backend/app/review/git.py`.

**Interfaces — produces:**

```python
# git.py
def run_git_bytes(repo: Path, args: list[str], stdin: bytes | None = None) -> bytes   # run_git uses it
def has_head(repo: Path) -> bool

# index_files.py
Version = Literal["index", "HEAD"]
MAX_SOURCE_BYTES = 1_000_000
def tracked_paths(repo: Path, version: Version) -> list[str]        # regular files only; [] with no HEAD
def read_many(repo: Path, paths: Iterable[str], version: Version) -> dict[str, str]   # missing, binary, too large: left out
def unstaged_removed_lines(repo: Path, paths: list[str]) -> dict[str, set[int]]       # index lines that the working copy changed
```

**Rules:** one `git cat-file --batch` for all paths. Secret-like names, paths `read_staged_file` refuses, paths holding a newline, symlinks (mode 120000) and submodules (160000) are never requested. Bytes decode as UTF-8 with replacement; a NUL byte in the first 8,000 means binary. `tracked_paths` uses `ls-files -s -z` or `ls-tree -r -z HEAD`.

- [ ] **Step 1: Failing tests:** a file staged in part returns the staged text; `HEAD` returns the committed text; no commit yet gives `[]` and `has_head` false; a tracked `.env` and `server.pem` are listed nowhere and never requested (assert on the bytes sent to git); a symlink is left out (created with `git update-index --cacheinfo 120000`, so it runs on Windows); names with spaces and non-ASCII letters; a Latin-1 file is returned with replacement characters; 300 files start one content process (count the calls); `GIT_INDEX_FILE` from the environment is honoured.
- [ ] **Step 2: See them fail. Step 3: Implement. Step 4: Review tests, mypy, ruff.**
- [ ] **Step 5: Commit** `feat(review): read many staged files with one git call`

### Task 6: Following Python imports

**Files:** Create `backend/app/graph/resolver.py`, `backend/tests/graph/test_resolver_python.py`.

**Interfaces — produces:**

```python
@dataclass(frozen=True)
class ImportEdge: path: str; target: str; name: str | None; line: int; end_line: int
@dataclass(frozen=True)
class NotFollowed: path: str; line: int; what: str      # the import as written, or why a file was not read
@dataclass(frozen=True)
class Resolved: edges: tuple[ImportEdge, ...]; not_followed: tuple[NotFollowed, ...]

class Resolver:
    def __init__(self, paths: Collection[str], read: Callable[[str], FileSyntax | None], aliases: Aliases | None = None) -> None
    def resolve(self, syntax: FileSyntax) -> Resolved
```

**Rules**
- An absolute import is tried from each folder above the importing file, **the repository root first, then deeper**; then from every folder that holds `pyproject.toml` or `setup.py`, and that folder's `src`. A first name in `sys.stdlib_module_names` is outside.
- `a.b` is `a/b.py`, `a/b/__init__.py`, or a folder `a/b` without `__init__.py` (then only its submodules are targets).
- `from a import b`: the submodule `a/b` if it exists, else the file of `a`. If that file is an `__init__.py` that itself imports `b`, follow it to the defining file, at most 8 steps, and give **both** edges.
- A dotted module use gives an edge to the deepest file it names.
- Not found: outside the project, unless it is relative or its first name is a folder or module of the project. Then it is `NotFollowed`.

- [ ] **Step 1: Failing tests** on small made-up trees: each rule above; this repository's layout (`backend/app/chat` has no `__init__.py`); `import types` beside a `types.py` is outside; `src/` layout with tests beside it; a circular re-export ends; a `read` that returns `None` for a re-exporting file gives an edge to that file and no crash.
- [ ] **Step 2: See them fail. Step 3: Implement. Step 4: Graph tests, mypy, ruff.**
- [ ] **Step 5: Commit** `feat(graph): follow Python imports to files`

### Task 7: The rules file

**Files:** Create `backend/app/graph/rules.py`, `backend/tests/graph/test_rules.py`.

**Interfaces — produces:**

```python
RULES_FILE = "rip-rules.toml"
@dataclass(frozen=True)
class Rule: name: str; files: tuple[str, ...]; cannot_import: tuple[str, ...]; exceptions: tuple[str, ...]; reason: str
@dataclass(frozen=True)
class Rules: rules: tuple[Rule, ...]; problems: tuple[str, ...]

def parse_rules(text: str) -> Rules
def matches(pattern: str, path: str) -> bool
def dead_patterns(rules: Rules, paths: Collection[str]) -> list[str]
def broken(rules: Rules, path: str, target: str) -> list[Rule]
def new_violations(before: Iterable[ImportEdge], after: Iterable[ImportEdge], old: Rules, new: Rules,
                   renames: Mapping[str, str]) -> list[tuple[Rule, ImportEdge]]      # renames: old path -> new path
def loosened(old: Rules, new: Rules, head_paths: Collection[str], renames: Mapping[str, str],
             deleted: Collection[str]) -> list[str]                                   # names of old rules
STARTER: str     # what --init writes: comments, one commented-out rule
```

**Rules**
- Patterns: `/` separates; `**` is any number of folders, none included; `*` and `?` stay inside one name; everything else is literal and case matters. A pattern without a wildcard is one exact path.
- Keys: `name`, `files`, `cannot_import` required; `except`, `reason` optional. Any other key or table is a problem, and so are a wrong type, an empty list and a repeated `name`. No rule at all is not a problem: `rules == ()`.
- A file in `except` may import anything the rule forbids.
- **`new_violations`.** The importing file is always judged at its own path in that version. Only the target follows renames:

  | Edge | Judged by new rules with | Judged by old rules with |
  |---|---|---|
  | before | target renamed forward | target as it is |
  | after | target as it is | target renamed back |

  An edge is broken if either set forbids it. Report an after-edge that is broken when no broken before-edge has the same (file renamed forward, target renamed forward, name).
- **`loosened`.** Take the files in `HEAD`, drop the deleted ones. An old rule is loosened if it forbade some pair (file, target) and no new rule forbids the same pair at the renamed paths. Work per target with sets of files, not pair by pair.

- [ ] **Step 1: Failing tests:** a table of 12 pattern cases (`src/**/a.py` matches `src/a.py`; `src/*.py` does not match `src/x/a.py`; `src/**` matches everything below `src`); `[[rules]]`, a misspelt key, a string where a list belongs, invalid TOML; `dead_patterns` for each of the three lists. For `new_violations`: a new import; an old one reformatted; a file moved into a forbidden folder; a target renamed with its importer and the rule updated (silent); a rule added over an old import (silent); a rule loosened in the same commit as its import (reported). For `loosened`: a rule removed; `except` extended; a path narrowed; a rule split in two (silent); a renamed target replaced (silent); a comment edited (silent); the file deleted.
- [ ] **Step 2: See them fail. Step 3: Implement. Step 4: Graph tests, mypy, ruff.**
- [ ] **Step 5: Commit** `feat(graph): import rules, and how they are compared`

### Task 8: Import rules in the review and `rip boundaries`

**Files:** Create `backend/app/review/import_rules.py`, `rip-rules.toml`, `backend/tests/review/test_import_rules.py`, `test_boundaries_command.py`, `backend/eval/review/timing.py`. Modify `engine.py`, `models.py` (`side` gains `"current"`), `report.py`, `help_text.py`, `cli.py`, `frontend/src/types/api.ts`, `.github/workflows/ci.yml`, `docs/architecture/backend/review.md`.

**Interfaces — produces:**

```python
def check_import_rules(repo: Path, staged: list[StagedPath], files: list[FileDiff]) -> RuleCheck
@dataclass(frozen=True)
class RuleCheck: findings: list[Finding]; not_followed: list[NotFollowed]; not_run: list[NotRun]
def check_everything(repo: Path) -> BoundariesReport     # for `rip boundaries`
def render_boundaries(report: BoundariesReport) -> str
# ReviewReport gains: not_followed: tuple[NotFollowed, ...] = ()     JSON: "not_followed": [{"path", "line", "what"}]
```

**Rules**
- Does nothing, and imports nothing from `graph`, if `rip-rules.toml` is in neither `HEAD` nor the index. Skipped with `SKIPPED_FOR_SECRET` if a secret file is staged.
- Reads only staged Python (and, from Task 10, TypeScript) files in both versions, through `read_many`, plus any `__init__.py` the resolver asks for.
- **RIP-B1** at the import's line. `side="added"` if that line was added, else `"current"`; a note on the line or the line above counts for both. Message: `<target> is not allowed here by your rule "<name>" (<reason>)`.
- **RIP-B2**, one per loosened rule, on `rip-rules.toml` with no line: `your rule "<name>" was loosened; read the change to rip-rules.toml`. `accept_without_note=True`.
- **RIP-B3**, one per problem or dead pattern. `can_accept=False`. A file with no active rule gives one informational RIP-B3: `rip-rules.toml has no active rule`.
- `rip boundaries` exits 1 for a broken rule, else 2 for no rules file, a problem, a dead pattern, no active rule, or a file under a rule's `files` that could not be read; else 0. An import that can't be followed changes nothing. No time limit. Output as in the design.
- The text report lists at most 10 imports or files it could not follow, then a count.
- With no file: `No rip-rules.toml here. Run "rip boundaries --init" to create one.` `--init` never overwrites.
- This repository's rules: Chat never indexes (ADR-0012); Retrieval never indexes (ADR-0004); Indexing never searches; Repository stands alone (may use Core only); Graph uses only Repository and Core; the light graph files don't use Repository.

- [ ] **Step 1: Failing tests** in real git repositories: every form in the design's "counts" column, for Python; the seven `new_violations` cases of Task 7 end to end; no commit yet; a violation in RIP's own review folder; a note accepts B1 on an added and on a current line; `--accept-reviewed` clears B2, also when the file was deleted; B3 can't be accepted; a rule's target renamed without updating the rule gives B3; an unparsable file is in `not_followed`; a crash inside gives `not_run` and leaves the other findings. For the command: each exit code; `--init` then `rip boundaries` exits 2 before anything is staged. A real run in a subprocess with a rules file and a staged Python file loads none of `pydantic`, `pathspec`, `chromadb`, `fastapi`, `ollama`, `tree_sitter`.
- [ ] **Step 2: See them fail. Step 3: Implement. Step 4: Review and graph tests, mypy, ruff.**
- [ ] **Step 5: Run `uv run rip boundaries` on this repository:** exit 0. Break one rule by hand, see exit 1, undo it. Add the CI step `uv run rip boundaries` after MyPy.
- [ ] **Step 6: Measure the hook:** `python -m eval.review.timing` runs the whole command 20 times each for: this commit's parent code with no rules file; no rules file; 20 Python files with rules. Medians: at most 30 ms more, and at most 0.5 s more.
- [ ] **Step 7: Commit** `feat(review): enforce import rules for Python (RIP-B1 to B3)`

### Task 9: Reading TypeScript

**Files:** Create `backend/app/graph/typescript_reader.py`, `backend/tests/graph/test_typescript_reader.py`. Modify `pyproject.toml`, `uv.lock`.

**Interfaces — produces:**

```python
class ParserUnavailable(Exception): ...
def read_typescript(path: str, text: str) -> FileSyntax        # .ts .tsx .js .jsx .mjs .cjs .mts .cts
def syntax_tree(path: str, text: str) -> "Tree"                # for typescript_uses
```

**Rules:** `.ts`, `.mts` and `.cts` use the TypeScript grammar; the rest TSX. `tree_sitter` is imported inside the function; an `ImportError` or a grammar that won't load raises `ParserUnavailable`. Definitions: top-level functions, classes and their methods, interfaces, types, enums, `const`/`let`/`var` (kind `function` when the value is a function), members of a top-level object literal as `api.readFile`, and `default`. A parameter with `?` or a default is optional; a destructured one is named by position (`{1}`). `exports` holds `export { a as b }`, exported declarations and `default`. Imports: static, `import type`, `export … from`, `export *`, `require("…")`, `import("…")`. `root_node.has_error` sets `partly_read`.

- [ ] **Step 1: Confirm the licence of `tree-sitter`** in its source repository. If it is not MIT, BSD or Apache-2.0, stop and ask the owner. Then `uv add tree-sitter==0.27.0 tree-sitter-typescript==0.23.2`, and check the wheels exist for Windows, Linux and macOS in `uv.lock`.
- [ ] **Step 2: Failing tests:** one per definition and import form above; a JSX file; CommonJS; `typeof import("…")` sets `partly_read` and keeps the other imports; non-ASCII text before an import keeps line numbers; `sys.modules["tree_sitter"] = None` raises `ParserUnavailable`.
- [ ] **Step 3: See them fail. Step 4: Implement. Step 5: Graph tests, mypy, ruff,** and `uv build` then an isolated `uv tool install` of the wheel into a temporary folder: `rip --help` works. Remove it after.
- [ ] **Step 6: Commit** `feat(graph): read definitions and imports from TypeScript`

### Task 10: Following TypeScript imports, and their rules

**Files:** Create `backend/app/graph/aliases.py`, `backend/tests/graph/test_aliases.py`, `test_resolver_typescript.py`. Modify `resolver.py`, `import_rules.py`, `rip-rules.toml`, `docs/architecture/backend/review.md`.

**Interfaces — produces:**

```python
class Aliases:
    problems: tuple[NotFollowed, ...]
    def expand(self, importing: str, module: str) -> list[str]      # candidate paths, best first
def load_aliases(paths: Collection[str], read: Callable[[str], str | None]) -> Aliases
```

**Rules**
- For a file, the nearest folder above it with `tsconfig.json` or `jsconfig.json`. From there follow relative `references` (a folder means its `tsconfig.json`) and relative `extends` (text or list), each file once. An `extends` naming a package is a problem entry, not an error.
- JSON with `//` and `/* */` comments and trailing commas. A `//` inside a string stays.
- `paths` is relative to `baseUrl`, or to the declaring file without one. The longest matching prefix wins. `baseUrl` alone also resolves bare names.
- A path is tried as written; then with `.ts .tsx .d.ts .js .jsx .mts .cts .mjs .cjs`; then as a folder with `index` and those endings. `./x.js` also means `./x.ts` and `./x.tsx`.
- A named import through an `index` file or any file whose only role for that name is `export … from` follows to the defining file and gives both edges. An ordinary third file that imports and then exports a name is not followed.
- Not found: `NotFollowed` for a relative path or an alias; anything else is an installed package.
- `ParserUnavailable`: Python files are still judged, and `not_run` gains `import rules for TypeScript (the parser could not load)`.

- [ ] **Step 1: Failing tests:** this repository's real three `frontend/tsconfig*.json`, where `@/lib/x` in `frontend/src/a.tsx` resolves; each rule above; the forms in the design's "counts" column for TypeScript, end to end in git; the missing parser with `.env` staged still blocks, and without it gives exit 2 with the Python findings; a parser that ends the process (`os._exit(3)`) still can't let a staged `.env` through. A staged TypeScript commit with rules loads `tree_sitter` and none of the other forbidden modules.
- [ ] **Step 2: See them fail. Step 3: Implement. Step 4: All backend tests, mypy, ruff.**
- [ ] **Step 5: On this repository,** every frontend import resolves except the stylesheet. Add a rule to `rip-rules.toml`: `frontend/src/components/ui/**` cannot import `frontend/src/features/**` (if today's code breaks it, choose another that holds and say so). Re-run `eval.review.timing` with 10 Python and 10 TypeScript files: at most 0.5 s more.
- [ ] **Step 6: Planted and clean cases** for B1 to B3 in both languages in `backend/eval/review/planted.py`: all caught, no false alarm. The Sprint 16 numbers for the older checks do not change.
- [ ] **Step 7: Commit** `feat(review): enforce import rules for TypeScript`

### Task 11: Who uses what

**Files:** Create `backend/app/graph/python_uses.py`, `typescript_uses.py`, `snapshot.py`, `service.py`, `wording.py`, `backend/tests/graph/test_python_uses.py`, `test_typescript_uses.py`, `test_snapshot.py`, `test_service.py`. Modify `backend/app/workspace/service.py`, `backend/app/dependencies/providers.py`.

**Interfaces — produces:**

```python
# snapshot.py
DefinitionKey = tuple[str, str]                                  # (path, qualified_name)
@dataclass(frozen=True)
class Use:
    target: DefinitionKey; path: str; line: int; end_line: int   # the whole call for a call
    inside: str                                                  # enclosing definition, "" at top level
    kind: Literal["call", "name", "import", "base", "type", "test"]
    through: str | None = None                                   # "VectorStore" when reached by an override
class Snapshot:
    paths: frozenset[str]; missing: int; not_followed: tuple[NotFollowed, ...]; partly_read: tuple[str, ...]
    def syntax(self, path: str) -> FileSyntax | None
    def uses_of(self, key: DefinitionKey) -> tuple[Use, ...]     # sorted: not tests first, then path, line
    def uses_in(self, path: str) -> tuple[Use, ...]
    def related(self, key: DefinitionKey) -> tuple[DefinitionKey, ...]   # overrides, both ways
    def tests_importing(self, paths: Collection[str]) -> tuple[str, ...]
class Readings: ...                                              # thread-safe cache by (path, sha256 of text), at most 20,000
def build_snapshot(files: Mapping[str, str], readings: Readings, *, extra_paths: Collection[str] = (),
                   deadline: float | None = None) -> Snapshot    # extra_paths: names that resolve but aren't read

# service.py
class SourceFiles(Protocol):
    @property
    def key(self) -> str: ...
    def texts(self) -> Iterator[tuple[str, str]]: ...
class CodeGraphService:
    def __init__(self, seconds: float = 15.0, keep: int = 4, recheck_seconds: float = 2.0) -> None
    def snapshot(self, files: SourceFiles) -> Snapshot

# workspace/service.py: RepositoryWorkspace gains  key  and  texts()   (built on _iter_text_files)
# providers.py: get_code_graph() -> CodeGraphService, cached, not in the list a model change clears
```

**Rules for Python uses** (the prototype `.eval-runs/sprint-20/prototypes/pg.py`, level 3, is the reference for behaviour, not for style)
- Names follow Python's scopes: parameters, locals, comprehensions, `except … as`, `with … as`, `match`, `global`, `nonlocal`, lambda. A class body's names are not visible in its methods.
- The type of an expression is known from: an annotated parameter; `self.x` assigned from one, from a constructor or from a call with a return annotation; an annotated or constructed local; an annotated class field; a property's return annotation; iteration over or indexing of an annotated list-like. `X | None`, `Optional`, `Annotated`, `Final` and `ClassVar` are unwrapped. Two different types for one name mean unknown.
- Methods resolve through base classes in the project, and `super()`.
- Calling a class is a `call` of the class **and** of its `__init__`.
- Fixtures count as uses in the parameters of tests and fixtures (`conftest.py` upwards). `monkeypatch.setattr("a.b.c", …)` and `patch("a.b.c")` with a fixed string are `test` uses.
- A use of a base method is also a use of each override, and the reverse, with `through` set to the base class's name.

**Rules for TypeScript uses:** block, function and catch scopes; shadowed names; default, renamed and namespace imports; re-exports; JSX elements; types; `lazy(() => import("…"))` as a use of `default`; `api.x` for a top-level object.

**Service:** one build at a time per key; others wait for it. The finished snapshot is swapped in whole and reused while every file's hash is the same, checked at most every 2 seconds. Past the time limit it returns a snapshot with `missing > 0` and one background thread finishes. At most 4 projects are kept, least recently used first out. A failed background build is logged by type and the next request tries again.

- [ ] **Step 1: Failing tests:** one per rule line above, on small sources, in both languages; a parameter that shares an imported name is not a use; `ChatService.chat` in this repository is used in `api/routes/chat.py` and `mcp_server/server.py`; `VectorStore.search` lists its implementations. For the service, with a slow fake source: a partial then a full answer; two threads cause one build; a changed file is seen after the recheck; a deleted file goes; the fifth project evicts the first; `refresh_model_configuration_if_changed` keeps the same service. `texts()` never yields `.env`.
- [ ] **Step 2: See them fail. Step 3: Implement. Step 4: All backend tests, mypy, ruff, `rip boundaries`.**
- [ ] **Step 5: Commit** `feat(graph): find the uses of every definition`

### Task 12: Measure the graph

**Files:** Create `backend/eval/graph/__init__.py`, `__main__.py`, `python_oracle.py`, `typescript_oracle.cjs`, `backend/tests/eval/test_graph_eval.py`. Modify `docs/sprints/sprint-20.md`. Create `docs/architecture/backend/graph.md`.

- [ ] **Step 1: Write the comparison:** `python -m eval.graph --root ..` compares every use with mypy's resolved tree and with the TypeScript checker (from `frontend/node_modules`). It prints precision and recall for functions, classes, constructors, public methods outside tests, interface methods, all methods and TypeScript top-level names, with counts. Reference: `prototypes/oracle.py`, `pcmp.py`, `tsoracle.cjs`, `tcmp.py`. The unit tests cover the arithmetic on hand-made sets, not mypy.
- [ ] **Step 2: Run it.** Needed: 95% precision per language; 90% recall for Python methods outside tests; 95% for the rest. If it misses, fix Task 11 before going on.
- [ ] **Step 3: Check 50 uses by eye** per language, 10 of each kind, and 20 uses the graph missed. Record both with their causes.
- [ ] **Step 4: Commit** `test(eval): compare the graph with mypy and TypeScript` with the numbers in the sprint report.

### Task 13: What a change may have broken

**Files:** Create `backend/app/graph/impact.py`, `backend/app/review/impact.py`, `backend/tests/graph/test_impact.py`, `backend/tests/review/test_impact.py`. Modify `cli.py`, `report.py`, `help_text.py`, `docs/architecture/backend/review.md`.

**Interfaces — produces:**

```python
# graph/impact.py — pure
@dataclass(frozen=True)
class ChangedFile: old_path: str | None; path: str | None; added: frozenset[int]     # staged line numbers
@dataclass(frozen=True)
class ImpactPlace: path: str; line: int; inside: str; note: str | None               # "fixed in your working copy, not staged"
@dataclass(frozen=True)
class ImpactItem:
    path: str; name: str
    what: str                     # 'now requires "citation_checker"', 'was removed'
    places: tuple[ImpactPlace, ...]; more: int; already_updated: int; through: str | None
    called_by: str | None = None
@dataclass(frozen=True)
class Impact:
    items: tuple[ImpactItem, ...]; others: tuple[ImpactItem, ...]    # others: changed inside only
    other_places: int; tests: tuple[str, ...]
    not_followed: tuple[NotFollowed, ...]; partly_read: tuple[str, ...]; missing: int
    untracked: int = 0            # source files git does not track; set by staged_impact
def call_change(old: tuple[Parameter, ...], new: tuple[Parameter, ...]) -> str | None
def find_impact(head: Mapping[str, str], index: Mapping[str, str], changed: list[ChangedFile],
                unstaged: Mapping[str, set[int]], readings: Readings) -> Impact
# review/impact.py
def staged_impact(repo: Path) -> Impact
def render_impact(impact: Impact, *, show_all: bool) -> str
def impact_data(impact: Impact) -> dict[str, object]
```

**Rules**
- `call_change`, first that applies: a new required parameter or one that became required, `now requires "x"`; a missing one, `no longer takes "x"`, or `"x" is now called "y"` when one name changed in place; a changed order, `takes its arguments in a different order`; positional to keyword, `"x" must now be named`. A new optional parameter is `None`. A lost `*args` or `**kwargs` counts as missing.
- A change to `__init__` is reported on the class: `ChatService(...)`.
- `head` holds only the changed files' old versions; `index` holds every tracked source file.
- Removed: in `HEAD`'s file and not in the staged one, unless the staged file still offers the name through an import. In TypeScript, a name that is no longer exported counts as removed. A deleted or moved file removes all its names at the old path. Uses are looked up in the index with the old paths passed as `extra_paths`. The same file is not searched.
- A place is **already updated** if any of its lines is in that file's `added`. It is counted, not listed.
- For a removed name, one place per file: the import line, with `imports it; N more uses in this file`. For a changed call, `call`, `base` and `test` uses.
- Limits: 20 lines in all, headings included, 8 places per item, removed first, then changed calls; ordinary code before tests. `--impact=all` lifts them and prints `others`.
- A definition with `called_by` says `also called by the framework (@router.post)`. With untracked source files: `Not looked at: N untracked files`.
- Output exactly as in the design, ending with the sentence from `wording.py`. In `--json`: `impact` and `impact_error`. An error there is `the impact list did not work (<type>)`, on stderr in text, and the exit code is the report's.
- `--impact` needs `--staged`, and is refused with `--install-hook`. With a secret file staged it prints `Impact: not run: a staged secret file already blocks this commit.`

- [ ] **Step 1: Failing tests.** `call_change`: a table of 14 pairs. `find_impact`: a required parameter added to a constructor, with one caller updated and two not; an optional one added (nothing listed); a removed function still imported; a name that became an import in the same file (nothing); a file moved with importers updated, and not updated; an interface method changed, with its implementations listed `through` it; a body-only change (count only). In git: **a caller fixed but not staged is listed with its note**; a file staged in part; no commit yet; a pure rename; an untracked source file is counted; a changed route names its decorator; a long change stays within 20 lines and counts the rest; output holds no source line.
- [ ] **Step 2: See them fail. Step 3: Implement. Step 4: All backend tests, mypy, ruff.**
- [ ] **Step 5: Measure over the last 100 commits** with a script in `backend/eval/graph/impact_history.py`: the list is empty for at least 70% and never over 20 lines; places found of places changed, for the commits that changed a signature, with misses by cause, Python and TypeScript apart. `--impact` on this repository takes under 5 s warm. Record all of it.
- [ ] **Step 6: Commit** `feat(review): show what a staged change may have broken`

### Task 14: Removed but still used, in the hook (RIP-G1)

**Files:** Create `backend/app/review/removed_names.py`, `backend/tests/review/test_removed_names.py`. Modify `git.py`, `engine.py`, `backend/eval/review/planted.py`, `docs/architecture/backend/review.md`.

**Interfaces — produces:** `check_removed_names(repo: Path, staged: list[StagedPath], files: list[FileDiff]) -> list[Finding]`; `git.grep_index(repo: Path, words: list[str]) -> list[str]`.

**Rules**
- Quick test first, with no parsing: a removed line of a Python or TypeScript file starts, without indentation, like a definition or an assignment, or a source file was deleted or renamed. Otherwise return at once and import nothing from `graph`.
- Then read those files in `HEAD` and the index and apply Task 13's rule for "removed". For a deleted or renamed file, search for the last part of its module name (the folder's name for `__init__.py` and `index` files).
- `git grep --cached -l -w -F -z -e …`, in batches of at most 20,000 characters, limited to source endings. Parse only the matching files, confirm the import with `Resolver` and the old paths. At most 200 files; beyond that, `NotRun("removed names", "too many files mention them")`.
- One finding per importing file, at its import line, `side="current"`, `informational=True`, `can_accept=False`: `uses count_tokens, which this commit removes from backend/app/core/tokens.py`.
- Skipped with a staged secret file. Its own error handler, as every check.

- [ ] **Step 1: Failing tests:** removed and still imported, in both languages; the importer updated in the same commit; the importer fixed but not staged (reported); a name that became an import in the same file (silent); a same-named local elsewhere (silent); a moved file; a commit that removes nothing starts no `git grep` and loads no `graph` module; `--block` does not block on it. For three planted repositories, RIP-G1 and `--impact` name the same importing files.
- [ ] **Step 2: See them fail. Step 3: Implement. Step 4: Review tests, mypy, ruff.**
- [ ] **Step 5: Measure:** every planted case, no false alarm over this repository's history, `eval.review.timing` within the limits of Task 8. If it misses, take RIP-G1 out and record it.
- [ ] **Step 6: Commit** `feat(review): warn when a commit removes something still imported (RIP-G1)`

**Stop point: everything before a commit is complete.** Tell the owner and ask whether to go on.

### Task 15: Impact and the graph for the app and agents

**Files:** Create `backend/app/graph/views.py`, `frontend/src/features/review/Impact.tsx`, `Impact.test.tsx`, `backend/tests/graph/test_views.py`. Modify `backend/app/api/routes/review.py`, `workspace.py`, `backend/app/mcp_server/server.py`, `models.py`, `frontend/src/types/api.ts`, `features/review/ReviewPage.tsx`, `frontend/src/rendered/states.tsx`, their tests, `docs/architecture/backend/mcp-server.md`, `workspace.md`.

**Interfaces — produces:**

```python
class GraphPlace(BaseModel): path: str; lines: list[int]; names: list[str]; is_test: bool
class FileGraph(BaseModel):
    path: str; name: str | None; language: str | None            # None: not covered
    definitions: list[str]; used_by: list[GraphPlace]; uses: list[GraphPlace]
    called_by: str | None; partly_read: bool; complete: bool; files_missing: int; truncated: bool; note: str
    not_read: list[str]                                         # files and imports not followed, at most 20
def file_graph(snapshot: Snapshot, path: str, name: str | None) -> FileGraph      # at most 200 places a side
```

- `GET /api/v1/workspace/graph?root_directory=&path=&name=`; an unknown path gives the 404 the file route gives, and an unknown name a 404 naming it.
- MCP: `file_graph(path)` and `find_usages(path, name)`, read-only, both returning `FileGraph`. `note` is the `wording.py` sentence.
- Review stream: `impact` after `checks` and before the change is read for the model, also when there is nothing for the model. Its data is `impact_data(...)`, or `{"error": …}`. It has its own error handler. `StagedReview` gains `impact` and `impact_error`, filled before its early return.
- The page shows impact between the checks and the opinion: `Check these` with links that open the file at the line, the count line, and a "Show all" button. No place to check gives the design's quiet sentence.

- [ ] **Step 1: Failing tests:** the event order with and without parts, and for a pure rename; a crash in impact leaves `checks` and `opinion`; the page keeps the impact after `opinion` closes the stream; the MCP tools on this repository; a project that is not a git repository has a graph; a partial snapshot gives `complete: false`; a `.md` file gives `language: null`; the entry-point freshness test lists the new route as one that never searches; the page's list, "Show all" and links.
- [ ] **Step 2: See them fail. Step 3: Implement. Step 4: All backend tests, mypy, ruff, all frontend checks and `npm run test:rendered`.**
- [ ] **Step 5: Try it:** start the app, stage a removed function in a scratch repository, review it, follow a link.
- [ ] **Step 6: Commit** `feat: impact on the Review page and in MCP; the graph for agents`

**Stop point.**

### Task 16: Graph tab

**Files:** Create `frontend/src/features/code/GraphView.tsx`, `GraphView.test.tsx`. Modify `CodePanel.tsx`, `CodePanel.test.tsx`, `frontend/src/stores/uiStore.ts`, `lib/api/endpoints.ts`, `lib/api/queries.ts`, `rendered/states.tsx`, `docs/architecture/frontend/overview.md`.

**Interfaces — produces:** `uiStore`: `codePanelTab: "code" | "graph"`, `showCodePanelTab(tab)`; every `openFile` sets `"code"`. `useFileGraph(target: CodeTarget | null, name: string | null)`, asking again every 2 seconds while `complete` is false.

- Tabs with `role="tablist"` and arrow keys. Layout and wording as in the design: the "Show" picker, "Used by N places (may be incomplete)", tests folded, then "Uses N project files". Each line number is a button named `Open <path> at line <n>`.
- States: loading; error with retry; language not covered; partly read; no use found (`No use found. That does not mean there is none.`, or `Called by the framework (@router.post).`); still reading (`Reading the project: N files to go.`).

- [ ] **Step 1: Failing tests:** each state; a line button opens the file at that line in the Code tab; the picker sends `name`; arrow keys; polling stops when complete. **Step 2: See them fail. Step 3: Implement.**
- [ ] **Step 4: All frontend checks, and `npm run test:rendered`** with the new states added, in every theme and at the panel's 360 px minimum.
- [ ] **Step 5: Look at it in the app:** light and dark, `backend/app/chat/service.py` and `frontend/src/lib/api/errors.ts`.
- [ ] **Step 6: Commit** `feat(ui): the Graph tab shows what uses a file`

**Stop point.**

### Task 17: Used code in answers — only if Task 2 said go

**Files:** Create `backend/app/graph/related.py`, `backend/tests/graph/test_related.py`. Modify `backend/app/context_assembly/models.py`, `service.py`, `backend/app/chat/service.py`, `backend/app/core/config/models.py`, `providers.py`, their tests, `docs/architecture/backend/chat.md`.

**Interfaces — produces:** `RelatedCode(path, start_line, end_line, text)`; `ContextAssemblyRequest.related: list[RelatedCode] = []`; `related_code(snapshot, shown: list[tuple[str, int, int]], limit: int) -> list[RelatedCode]`; a new settings section `ChatSettings(use_code_graph: bool)` (`RIP_CHAT_USE_CODE_GRAPH`), default `false` until step 4 passes.

- Search excerpts are chosen first by today's code, unchanged. Related code uses only the tokens left. Ranges already shown are skipped. A definition too large for the space gives the used method, else its signature, else nothing.

- [ ] **Step 1: Failing tests:** with the feature on, the search excerpts are identical to those with it off, for a full and a nearly empty budget; no line is shown twice; a 5,000-token class gives only the used method; citations of a related excerpt pass the checker; a failing graph gives today's answer. **Step 2: See them fail. Step 3: Implement; backend tests, mypy, ruff.**
- [ ] **Step 4: Measure** from one frozen copy (`git archive`), arms alternating, two runs each, three arms. Time five questions first. `qwen3:8b` (about 0.7 h), then `qwen3:14b` (about 4.8 h) only if 8B passes. Exit criterion 9 of the design decides whether the default becomes `true`.
- [ ] **Step 5: Commit** `feat(chat): answers include the code that shown code uses` with the result.

### Task 18: Close the sprint

**Files:** Create `docs/adr/adr-0026-code-graph.md`, `docs/development/while-paused.md`. Modify `docs/adr/README.md`, `docs/roadmap/README.md`, `docs/architecture/system-overview.md`, `evolution.md`, `docs/sprints/sprint-20.md`, `README.md`.

- [ ] **Step 1: ADR-0026:** the graph, the changes to ADR-0023 (parsing in the hook, keys in ordinary files, agents and the checks) and, if Task 17 shipped, ADR-0012. The measured numbers, and every documented miss from the design.
- [ ] **Step 2: `while-paused.md`:** what can go wrong unattended (parser versions, key formats, new syntax, renamed folders under a rule), how to turn each part off, and open work with the command that resumes it, Sprint 19's `qwen3:14b` run included.
- [ ] **Step 3: Roadmap:** Sprint 20 done; the pause comes now; report mode, saving to disk and voice after it.
- [ ] **Step 4: Check each of the design's ten exit criteria** and write the result beside it, misses included. Run every backend and frontend check once more.
- [ ] **Step 5: Freeze the report and commit** `docs: Sprint 20 freeze report and ADR-0026`. Offer the owner the release and installing the hook in this repository. Do neither without a yes.
