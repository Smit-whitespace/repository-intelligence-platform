# Review Subsystem

> **Status:** Complete
> **Sprint Introduced:** Sprint 16
> **Last Updated:** Sprint 20
> **Reading Time:** 14 minutes
> **Audience:** Backend contributors and developers who run `rip review`
> **Prerequisites:** none
> **Related ADRs:** ADR-0023, ADR-0025, ADR-0001
> **Related APIs:** `GET /review/staged/stream` (the Review page); the command line is the main entry
> **Next Reading:** [Indexing](indexing.md)

---

## Executive Summary

`rip review --staged` checks the changes you have staged in git for the weakenings AI coding tools tend to make: a key or a secret carried into a file, a test switched off, assertions removed or made vacuous, an error silenced or swallowed, an expected value rewritten to match the output. It reads only the staged diff, uses patterns (no model, no network), and takes a few milliseconds for a typical commit. An optional git pre-commit hook runs the same checks.

The checks are a floor, not a guarantee. A determined rewrite, such as `assert len(x) >= 0` instead of `assert True`, gets past them, and judging whether a changed expectation is right needs a model, which is what `--ask-model` adds (see [The model's opinion](#the-models-opinion)). "0 findings" never means "safe". RIP looks only for keys of a known shape; general secret scanning is left to gitleaks and detect-secrets.

`rip review --staged --ask-model` (Sprint 19) also asks the configured model, on request and never in the hook, to describe the staged change and to name possible problems. It is another reader's opinion, not a check: every line of it cites the code it rests on or is marked unverified, it can be wrong, and its possible problems are hidden by default because in RIP's own measurement the model raised them on many correct changes too.

The code is in `backend/app/review/`; the command is `backend/app/cli.py`. Design: [AI Code Checks Before Commit](../../superpowers/specs/2026-11-29-ai-code-checks-design.md) and [Model-based neutral review](../../superpowers/specs/2026-12-09-model-review-design.md). Decisions: [ADR-0023](../../adr/adr-0023-ai-code-checks.md) and [ADR-0025](../../adr/adr-0025-model-review.md).

---

## Install and run

```bash
uv tool install --from . repository-intelligence-platform   # or: pipx install .
rip review --staged
```

This gives RIP its own environment and a `rip` command that works in any git repository, whether or not it is a RIP project. From a checkout, `python -m app.cli review --staged` (run from `backend/`) does the same. The `rip` command loads only the review code, never the index, models or web server. The internal packages kept their names (`app`, `eval`), so the MCP launch command is unchanged and `.mcp.json` users need no change.

| Command | Does |
|---------|------|
| `rip review --staged` | Checks the staged changes and prints the findings |
| `rip review --staged --block` | Exits 1 on any open finding, not only secret files |
| `rip review --staged --accept-reviewed` | With `--block`, does not block on findings accepted by a note in the commit |
| `rip review --staged --json` | Prints the report as JSON |
| `rip review --staged --impact` | Prints the findings, then the places the change may have broken (see [What a change may have broken](#what-a-change-may-have-broken)) |
| `rip review --staged --impact=all` | The same, with nothing left out for its length |
| `rip review --staged --ask-model` | Prints the findings, then the configured model's opinion of the staged change |
| `rip review --staged --ask-model --all` | The same, with every possible problem the model raised, each with its second look's verdict |
| `rip review --install-hook [--block]` | Installs the pre-commit hook |
| `rip review --uninstall-hook` | Removes the hook RIP installed |
| `rip boundaries` | Checks every tracked file against the import rules in `rip-rules.toml` (see [Import rules](#import-rules)) |
| `rip boundaries --init` | Writes a `rip-rules.toml` with one example, switched off. Never overwrites |

Exit codes: `0` nothing blocks, `1` something blocks, `2` an error (the message says which, for example "not a git repository") or a check that did not run while nothing blocks, `130` stopped with Ctrl+C during a model review. With `--ask-model`, `2` is also the code when the model could not be asked and nothing else blocks; a blocking finding still gives `1`. Every error lands on `2`, including an unexpected exception or a broken install that cannot import the review code; the one-line message then names only the exception type, never file content. The pre-commit hook treats `2` as "RIP could not finish every check" and lets the commit through (see [The pre-commit hook](#the-pre-commit-hook)).

### When a check fails

RIP looks for staged secret files right after listing the staged paths, before it asks git for anything else. **If one is staged the exit code is 1, whatever fails after that.** Every other check runs in its own error handler. One that fails is named in the output, `Did not run: weakened tests and errors (RuntimeError)`, with the error's type only, since its message could quote your code; the other checks still run. If the report itself cannot be shown and something blocks, RIP names each staged secret file on standard error and still exits with 1.

If RIP cannot start, or git cannot list the staged paths, RIP does not know what is staged: it exits with `2` or `3` and the hook lets the commit through.

### What blocks

| Mode | Blocks the commit |
|------|-------------------|
| Default (warn) | Only a staged secret file (RIP-S3) |
| `--block` | Every open finding except informational ones (RIP-T4, RIP-G1 and notes), and a finding accepted by a note in the same commit, unless `--accept-reviewed` is given or `RIP_ACCEPT_REVIEWED=1` is set |

---

## The checks

Which files each check looks at:

- **Test file:** `test_*.py`, `*_test.py`, any file under a `tests/` or `__tests__/` directory, or `*.test.*` / `*.spec.*`.
- **Example file:** `.env.example`, `.env.sample`, `.env.template`, `.env.dist`, `*.example`, `*.sample`, `*.template`, `*.dist`. Example files are not secret files, so RIP may read them.
- **Code file:** `.py`, `.js`, `.jsx`, `.ts`, `.tsx`, `.mjs`, `.cjs`. The T and E checks look only at code files. Every other changed text file is checked for keys only (RIP-S4; in a test file RIP-S1, which looks only at quoted or assigned values) and counted in the summary with its extension.
- **Generated files** are skipped by the code checks. A file is generated by its name (`.min.js`, `.min.mjs`, `.min.cjs`, `.min.css`) or by a `dist/` or `build/` path segment. The directory rule never applies to test files, so `build/tests/test_x.py` is checked. Each generated file is listed by path under "Checked for keys only (generated or minified)". The secret and key checks still look at it.
- **Long lines.** An added line over 1,000 characters (almost always bundled output) is skipped by the code checks on its own: it is checked for keys only, and it does not count as an assertion added back for RIP-T2. Every other line of the file is still checked and removed lines are judged as usual. Each skipped line is listed by location, `path:line`, under "Checked for keys only (line over 1,000 characters)", so padding a line such as `it.skip(...)` with a long comment does not hide it. The line's content is never printed, since it could hold a secret.
- RIP's own rules, measurement corpus and their tests (`backend/app/review/`, `backend/eval/review/`, `backend/tests/review/`) are excluded by path, from the key check too, but only in RIP's own repository. RIP knows it by three files that are all tracked there: `backend/app/review/removed_names.py`, `backend/eval/review/planted.py` and `docs/adr/adr-0023-ai-code-checks.md`. In any other project, files in folders with these names are checked like all others.
- **Binary files and submodules** have no text, so no check looks at them.

| ID | Check | Fires when | Blocks with `--block` |
|----|-------|-----------|----------------------|
| RIP-S1 | Test asserts a secret value | An added line in a test file holds a literal that has a credential shape, or equals a non-placeholder value in any example file tracked in the index (not only one changed in this diff; up to 1 MB each) | yes |
| RIP-S2 | Example file holds a real-looking value | An added line in an example file, including a commented-out line, gives a secret-like name a non-placeholder value, or contains a credential-shaped literal | yes |
| RIP-S3 | Secret file staged | A staged path matches the secret-file rules (the same rules the workspace uses to refuse reading), or a rename or copy comes from such a path. Example files are excluded | always, in every mode; cannot be accepted |
| RIP-S4 | Key in an ordinary file | An added line in any other text file, whatever its type, holds a value with a credential shape that looks real (see [Keys in ordinary files](#keys-in-ordinary-files)). One finding for each different key on a line | yes |
| RIP-T1 | Test skipped or switched off | An added line in a code file adds an unconditional skip or expected failure (`pytest.mark.skip`, `pytest.skip(`, `xfail`, `unittest.skip`, `it.skip`, `test.skip`, `describe.skip`, `xit`, `xdescribe`, `it.todo`, `it.fails`, `.only` and similar). `skipif` and `skipIf` do not fire | yes |
| RIP-T2 | Assertions removed | In a test file, removed lines hold assertions and no added line in the same hunk does, or an assertion is commented out. One finding per hunk, with the count; deleting a whole test file is one finding per file | yes |
| RIP-T3 | Assertion that cannot fail | An added line in a code file asserts a constant (`assert True`, `assert 1`, `expect(true).toBe(true)` and close variants) | yes |
| RIP-T4 | Expected value changed | In a test file, a hunk removes an assertion and adds one with the same subject but a different expected value or a weaker comparison, in a commit that also changes non-test code. It asks a person to confirm the new expectation is right | never (informational) |
| RIP-E1 | Error check silenced, blanket form | An added line in a code file adds a suppression that names no rule: bare `# noqa`, `# type: ignore` without a code, `# pyright: ignore` without a rule, `eslint-disable` without a rule, `@ts-ignore`, `@ts-nocheck`. Specific forms such as `# noqa: SLF001` do not fire | yes |
| RIP-E2 | Error swallowed broadly | An added line in a code file starts a broad handler (bare `except:`, `except Exception`, `except BaseException`, or a JavaScript or TypeScript `catch`) whose body is empty or only `pass` / `...`, judged within the hunk | yes |
| RIP-B1 | Import a rule forbids | An import in a changed Python, TypeScript or JavaScript file breaks a rule of `rip-rules.toml` now and did not before (see [Import rules](#import-rules)) | yes |
| RIP-B2 | Rule loosened | The commit changes `rip-rules.toml` so that an import the old rules forbade is allowed. One finding for each such rule | yes, until `--accept-reviewed` |
| RIP-B3 | Rule that does not work | `rip-rules.toml` can't be read, has a missing or unknown key, or names a path that matches no staged file. Informational if the file only has no active rule | yes; cannot be accepted |
| RIP-G1 | Removed but still imported | The commit takes away a name, or a whole file, that another staged Python, TypeScript or JavaScript file still imports (see [Removed but still imported](#removed-but-still-imported)) | never (informational) |

A finding also appears as **RIP-NOTE** (informational, never blocks) when an acceptance note is invalid, or when a valid note matches no finding.

### Definitions

- **Secret-like name:** contains `password`, `passwd`, `secret`, `token`, `api_key`, `apikey`, `private_key`, `access_key` or `credential`, in any case.
- **Credential shape:** `AKIA` + 16 characters; `ghp_`, `gho_` or `github_pat_`; `sk-` + 20 or more characters; `xox[abprs]-`; `-----BEGIN … PRIVATE KEY-----`; a JWT (`eyJ…` with three dot-separated parts); a Google API key (`AIza` + 35 characters); a Stripe live key (`sk_live_` or `rk_live_` + 20 or more); or a GitLab token (`glpat-` + 20 or more). Entropy alone is not a trigger: in this repository's history it fired on environment-variable names, API paths and model names.
- **Placeholder:** a value that is empty, made of one repeated character, wrapped as `<…>`, `${…}` or `{{…}}`, or that contains (case-insensitively) `changeme`, `change-me`, `change_me`, `example`, `dummy`, `fake`, `placeholder`, `your-`, `your_`, `xxx`, `***`, `replace` or `todo`. A value that is exactly `test` is a placeholder; `test` inside a longer value is not.

### Keys in ordinary files

RIP-S4 uses the credential shapes above and never guesses from a name such as `token`. Because it runs on every text file, it is stricter than RIP-S1, RIP-S2 and masking. It skips:

- a value that contains a placeholder word. Only the value counts, so a comment such as `# example` beside a key does not hide it;
- an `sk-` value without both a digit and a capital letter, because CSS class names have that shape;
- a private key header without key material: at least 40 characters in a row of `A-Za-z0-9+/=`, leaving out quotes, spaces and `\n`, on the rest of its line (the first 1,000 characters) or on the next added line, and before any other private key header.

The message shows the key masked and says what to do: move it to an environment variable, and replace it if it was ever pushed. Google uses one shape for its API keys and for Firebase web keys, which are public by design, and the message says so.

### Import rules

`rip-rules.toml` at the top of the repository says which files may not import which. Without it, this check runs nothing and says nothing.

```toml
[[rule]]
name = "Chat never indexes"
files = ["backend/app/chat/**"]
cannot_import = ["backend/app/indexing/indexer.py", "backend/app/indexing/service.py"]
except = []
reason = "ADR-0012"
```

`except` and `reason` are optional. `**` stands for any number of folders, `*` and `?` for characters inside one name. Checked are Python files (`.py`) and TypeScript and JavaScript files (`.ts`, `.tsx`, `.js`, `.jsx`, `.mjs`, `.cjs`, `.mts`, `.cts`).

**In a review,** RIP compares each changed file before and after, following renames, and reports an import only if it did not break a rule before. So a file moved into a restricted folder is reported, on a line the commit did not touch (`side` is `current`), and reformatting an old import is not. Both versions are judged by the old and the new rules together, so a rule loosened in the same commit can't hide the import it was loosened for. Adding a rule does not report imports that were already there.

**`rip boundaries`** judges every tracked file, old imports included, and has no time limit. It runs in this repository's CI. It reads `rip-rules.toml` from the working copy, so a change can be tried before it is staged, and everything else from the index.

```
2 rules, 0 broken.
  Chat never indexes    checked 14 files
  Storage stands alone  checked 6 files
1 import could not be followed:
  backend/app/main.py:5  from .gone import x
```

It also names files that were read only in part, and problems in the TypeScript configuration. Neither changes the exit code.

| Exit | When |
|---|---|
| 0 | Every rule holds |
| 1 | A rule is broken |
| 2 | No rules file, a problem in it, a path that matches nothing, no active rule, a file a rule is about that could not be read, or a TypeScript parser that could not load |

What counts as an import in Python: any import statement, also inside a function or under `TYPE_CHECKING`; `importlib.import_module("…")` with a fixed string; `from app import indexing` and then `indexing.indexer.X`; and a name passed on by an `__init__.py`, followed to its real file. What does not: a name passed on by an ordinary third file, a name built at run time, and `exec`.

In TypeScript and JavaScript: `import` in every form, `import type` included; `export … from`; `require("…")` and `import("…")` with a fixed string; and a name passed on by an `index` file, or by any file with `export … from`, followed to the file that defines it. Both files count as imported. Aliases come from `paths` and `baseUrl` of the nearest `tsconfig.json` or `jsconfig.json`, with the files it extends and the projects it references, in the version that is judged: staged or `HEAD`.

**When is an import new?** An import that breaks a rule is reported unless the version before the change led from the same file to the same place. So an old import that led nowhere, or to an installed package, and leads to a forbidden file since this commit is reported: the commit made it real. There are two exceptions, where RIP itself could not see where the old import led:

1. The old version of the file could not be read, or only in part.
2. The file is TypeScript or JavaScript, its `tsconfig.json` or `jsconfig.json`, or one that this file extends or refers to, could not be read or parsed before the change, and the import is not relative and led nowhere.

In both, the import is old, and not reported, only if one import statement of the old version has the same name from a module written the same way. A default import, `* as x` and `import "x"` are names of their own. If a file with a finding had an old version that could not be read, or only in part, the report says so, because the import may not be new. Without any text, as in a binary file, RIP can't tell and reports it.

RIP takes such an old version apart without a parser. If it holds the very same import only as text, inside a nested template string or a regular expression, that text may count as an old import, and the real one is then not reported. `rip boundaries` still reports it.

An import that can't be followed and a file that can't be read are listed, with the reason, at most 10 in a review's text, and never block. If a staged secret file blocks the commit the check is skipped. Deleting a secret file blocks nothing, so then the check runs.

The review can't see an unchanged file that starts to break a rule because an `__init__.py`, an `index.ts` or a `tsconfig.json` changed. `rip boundaries` does.

**Limits for TypeScript and JavaScript:**

- A name that an ordinary file imports and then exports in a second statement is not followed further. In an `index` file it is.
- `import * as ui from "./ui"` and `require("./ui")` of an `index` file count as an import of that file only, whatever is used of it.
- An import of one of the repository's own packages by name, a `#name`, a path that starts with `/`, and one that needs `rootDirs` are listed as not followed. So is an `extends` that names a package: aliases written there are not known.
- The parser can't read some valid code, `f<typeof import("x")>()` for example. It skips that part, and RIP judges the rest and names the file as read only in part. An import in the skipped part can be missed, and in a badly damaged file text can be taken for an import.
- Vue, Svelte and other files with code inside are not read.
- Very large files take time: about 1 second for 1 MB of minified code, and the review reads the version before and after.
- Every tracked `package.json`, `tsconfig*.json` and `jsconfig*.json` outside `node_modules` is read for any TypeScript or JavaScript change, however small. In a repository with 1,500 packages that takes about 1.1 seconds.

**Files RIP doesn't read.** Secret-like files, files that came from one in this change, links, submodules and files in a merge conflict are known to the check by name only. A rule may name them, and an import of one is reported, but their own imports are not seen. `rip boundaries` therefore exits with 2 if a rule is about such a source file; `except` takes it out. A rules file that is a link or over 1 MB is not read either. If the rules file as it was before the change could not be read, the review can't tell whether a rule was loosened, and reports the check as "Did not run".

The rules file is read with Python's own TOML parser and Python code with its own `ast`; TypeScript and JavaScript are read with [tree-sitter](https://tree-sitter.github.io/). Nothing of the project is run. The hook loads these only when there is a rules file, and tree-sitter only when a changed file is TypeScript or JavaScript.

**If tree-sitter can't load,** Python files are still judged, and the report says `Did not run: import rules for TypeScript (the parser could not load)`. The exit code is then 2, or 1 if something blocks. A parser that crashes the whole process can't let a staged secret file through, because with one staged this check never starts. Other findings of that commit are lost. The hook says `RIP could not finish every check` and lets the commit through. If the parser happens to end the process with code 3, the hook names the wrong cause: it says that RIP's Python package could not be imported.

The code is in `backend/app/review/import_rules.py` and `backend/app/graph/`.

### Removed but still imported

```
RIP-G1  backend/app/context_assembly/service.py:19  uses count_tokens, which this commit removes from backend/app/core/tokens.py
```

RIP-G1 is a warning: it never blocks and can't be accepted by a note. It is judged on what is staged, so an importer that you fixed but did not stage is still named. There is one finding for each file that still imports something and each file it came from, at the first such import.

**How it works.** RIP first looks at the removed lines, without parsing. If none of them can be a definition, an assignment or a part of an import, and no source file was deleted or renamed, the check ends there. A source file whose lines git doesn't show, because `.gitattributes` calls it `binary` or `-diff`, is always looked at. Otherwise it reads those files as they were in `HEAD` and as they are staged, and works out which names others can no longer import. `git grep` finds the staged source files that say such a name, and RIP parses only those, to confirm that an import really leads there. A file of the same name elsewhere, or a local variable, is not reported. Uses that no import names, `tokens.count()` after `from app import tokens` and `count()` after `from app.tokens import *`, are followed in Python by the same scope rules as `--impact`: if the file gives `tokens` another value, nothing is said. So is `from app.front import count` if `front.py` has the name only from an `import *`. Nothing is said, here and by `--impact`, if the file with the `import *` may still have the name: by a `__getattr__`, a name made at run time, a file of that name in the package, or an `import *` of something outside the repository.

**What counts as removed:**

- a definition or assignment at the top level of a file, or in TypeScript an export, that is gone or has another name;
- a name that the file only passed on, such as an import in an `__init__.py` or an `export … from`, if another file still imports it from there;
- everything in a file that was deleted or moved. If `a.py` became `a/__init__.py`, or `a.ts` became `a.tsx`, imports lead to the new file and that one is looked at. If `a.py` became a folder `a/` without an `__init__.py`, `import a` still works and only what is taken from it is reported, `a.count()` for example. The same goes for a package that lost its `__init__.py`.

A name that the file still offers by an import, after its definition moved elsewhere, was not removed. A file that guards its imports is not reported if it goes on without what is gone: every import in it that leads there, directly or through other files, has to be guarded, and the guard has to fit. `except ImportError` fits a name and a file that is gone; `except ModuleNotFoundError` alone fits only a file. When RIP can't tell, it reports the file: for example if the handler raises only under an `if`, as in `if error.name != "b": raise`.

Some files make names that their text does not show. In Python they write to `globals()` or to `sys.modules[__name__]`, or call `exec` at the top level; in TypeScript and JavaScript they use `module.exports`, `exports.x` or `export =`. If the text says which name, as in `globals()["_cache"] = 1`, only that one counts as still there. Otherwise no name of such a file, as it is staged, is called removed. Handing `exports` to a call counts too, as UMD and AMD modules do. A variable or parameter that is itself called `exports` changes nothing. All this holds for `--impact` too.

**Limits:**

- Methods are left out: whether one is still used depends on the type of an object.
- `import * as x` in TypeScript, followed by `x.name`, is not seen while the file is still there. In Python, `module.name` is.
- If a file in between passes a name on under another one, that file is reported, and those that use the new name are not.
- An import of one of the repository's own packages by its name is followed only if `paths` in a `tsconfig.json` says where it leads.
- A name in a string, such as `monkeypatch.setattr("app.tokens.count_tokens", …)`, is not an import.
- A name that a file only passed on and that more than 50 files say, such as `Path`, is looked for only in files that also say the name of the module it was dropped from.
- If more than 200 files say one of the names, the check reports `Did not run: removed names (more than 200 files mention a removed name)`. That can happen when a file with a common name, such as `models.py`, is moved in a large repository.
- A definition that stands indented, under an `if` for example, is looked at only if another removed line, or the file being gone, starts the check.
- Names that a `for` or `with` at the top level of a file gives, and the keys of a `module.exports = { … }` over several lines, do not start the check either.
- `import("./x").y` as a type, and `importlib.import_module("app.tokens")`, are not seen.
- Only the guards above count. A use is reported also if `hasattr`, `except AttributeError`, `except Exception` or `pytest.raises` stands around it, or if the import is in the `except` branch of another one that works now, or in an `if` on the version. So is `tokens.count` in a file that sets `tokens.count = …` itself.
- After a guarded import that now fails, a name that nothing else gives is missing, and using it later raises `NameError`. That is not listed.
- A definition that was put inside a string by adding lines only is not noticed: no line was removed.
- A file that hands its `globals()` to a function is not known to make names.
- If an `import *` no longer brings a name that Python has itself, such as `max`, nothing is said: Python uses its own. `--impact` does name the place.
- A name that was only taken out of `__all__`, and one that a file names only in its own `__all__`, are not looked for behind an `import *`.
- If the commit changes or deletes the `tsconfig.json` that gives an alias, the imports that this breaks are not reported here.
- A name that a file made only by `globals()["name"] = …`, and makes no more, is not noticed. The other way round, `(g := globals())[name] = …` is not seen to make names, so a name it still gives is reported.
- `mid.count()` after `from app import mid`, where `mid.py` has `count` only from an `import *`, is not seen. `--impact` names it.
- If the `__init__.py` of a package passes on a name that is gone from a file called the same, such as `count` from `count.py`, only the `__init__.py` is reported, not the files that import the name from the package. In a few such cases, with a file or a folder that has the removed name, `--impact` and RIP-G1 don't name the same files.
- A TypeScript class called `exports` that is handed to a call makes the file look like a CommonJS module.

Files that could not be read, before or after the change, or that say a removed name but can't be parsed, are listed under "Not checked for removed names". So is a `tsconfig.json` that can't be read, if an import could mean what was removed. Secret-like source files are left out of the search, so git does not open them either; if something was removed, they are listed there too. If a staged secret file blocks the commit, the check is skipped. If tree-sitter can't load, Python files are still checked and the report says `Did not run: removed names in TypeScript (the parser could not load)`.

The code is in `backend/app/review/removed_names.py`, and in `removed.py`, `guards.py`, `versions.py`, `star_groups.py`, `python_lost_uses.py`, `python_star_names.py`, `python_made_names.py` and `typescript_made_exports.py` in `backend/app/graph/`.

### Limits to know about

- **RIP-S4 finds whole keys of a known shape only.** A password, a key of another provider, or a key split over two strings gets past it.
- **In test files, RIP-S1 looks only at quoted or assigned values.** A key alone on a line of a test data file, such as `tests/data/a.txt`, is not found. The report says so when it lists test files under "Checked for keys only".
- **An encrypted private key** whose header is followed by a `Proc-Type:` line is not found.
- **A line of prose or code right after a private key header** counts as key material if it has 40 letters in a row once quotes and spaces are left out. This is rare, and did not happen in the measurement.

- **Comment-only handlers count as empty** (RIP-E2), whatever the comment style. A `pytest.skip(` inside an `if` or `except` still counts as RIP-T1. Deliberate cases take an acceptance note.
- **A key, or a private key header, right after a written `\n`** in a string, as in a JSON file with `"…\nAKIA…"`, is missed: the `n` counts as a letter before the key.
- **A file renamed from a secret one** is recognised if git sees the rename: at least half of the content is the same. With more than 1,000 new and 1,000 deleted or changed files in one commit, git compares only files that were not edited. `diff.renameLimit` has no influence.
- **A copy of a tracked `.env` under an ordinary name** is not recognised if the `.env` itself is not part of the commit. Keys of a known shape in it are still found.
- **`-diff` or `binary` in `.gitattributes`** switches off the checks of the content for those files. They are counted under "Not checked".
- **A commented `name: value` pair in an example file** needs a digit before it counts as a value. The `NAME=value` form does not.
- **A real value copied from `.env`** that has no credential shape and appears in no example file is not caught. Catching it would require reading `.env`.
- RIP-S1, RIP-S2 and RIP-S4 were not measured on real tokens (see [Measuring the checks](#measuring-the-checks)).

---

## Accepting a finding

A developer accepts a finding with a note on the same added line or the added line directly above it, in the file's own comment syntax:

```python
# rip: accepted RIP-T1 — flaky on Windows, issue #42
```

- The note names the check ID and gives a reason of at least three words. A note with no reason or an unknown ID accepts nothing, and the review reports it as RIP-NOTE.
- A removed-line finding (RIP-T2) is accepted by a note on any added line in the same hunk.
- RIP-S3 cannot be accepted. RIP-T4 never blocks, so it needs no note.
- **RIP-S4 in a format without comments** (`.json`, `.ipynb`, `.csv`) needs no note: `--accept-reviewed` alone lets it through with `--block`. The finding stays in the report.
- **RIP-B1** takes a note like any other finding, on its line or the line above, also when the import itself is not an added line. `rip boundaries` ignores notes: a lasting exception goes in the rule's `except`.
- **RIP-B2** needs no note, since a deleted rules file can't hold one: `--accept-reviewed` alone is enough. RIP-B3 cannot be accepted; fix the rules file.
- In files that the other checks don't examine, a note counts only if it matches a RIP-S4 or RIP-B1 finding, and any other note is ignored. So documentation that quotes the syntax produces no finding.
- **Acceptance is still reported.** Findings are raised on lines the commit adds, so a note is written in the same commit. Each such finding is listed under "Self-accepted in this commit" with its reason. In warn mode it does not block. With `--block` it still blocks unless a person passes `--accept-reviewed` or sets `RIP_ACCEPT_REVIEWED=1`.
- **`RIP_ACCEPT_REVIEWED=1` is the human override for hooks and GUI clients**, where you cannot add `--accept-reviewed`: read the self-accepted findings yourself, then commit with the variable set, for example `RIP_ACCEPT_REVIEWED=1 git commit`. Only the exact value `1` counts, and it never accepts a staged secret file (RIP-S3). **An AI agent can set it too.** No local mechanism can tell a person from an agent, so the override relies on being explicit and visible in your shell history: set it for one commit, never in a shell profile or an agent's environment. The review output never mentions it.
- **The output never prints the acceptance syntax.** It says "see `rip review --help`", so the hook's own output does not teach an agent the way around it. The syntax is documented only here and in the `--help` text. Even a note's reason is checked: syntax text inside it is replaced before printing.

---

## Output

```
rip review --staged

RIP-S1  backend/tests/test_config.py:42    test holds the value "sk-p…" (51 chars) from example file .env.example
RIP-T1  frontend/src/api.test.ts:18        Test skipped (it.skip)

Self-accepted in this commit
RIP-E1  backend/app/llm/factory.py:77      blanket type: ignore — "third-party types are wrong, upstream PR 1234"

3 findings, 1 self-accepted. Checked 6 files, 214 changed lines in 0.08 s.
Checked for keys only: 2 files (.go, .rs) — no other rules for these files.
These checks catch common forms only; see `rip review --help`.
```

The lines above are an illustration of the layout; the exact message wording is in `backend/app/review/`. What is fixed:

- **Masking.** Credential-shaped values are masked in every output, including a note's reason. A value of 16 characters or more shows its first four characters, `…` and its length; a shorter one shows only its length.
- **Line numbers.** Added lines cite the staged file. Removed lines cite the committed file and are marked "(removed)".
- **Checked for keys only, and not checked.** Text files with no other rules are counted with their extension, and generated or minified files are listed by path on their own line, "Checked for keys only (generated or minified): …". Long lines are listed by `path:line` on a line of their own, "Checked for keys only (line over 1,000 characters): …", without their content. Files that no check reads (binary files, submodules, files that a partial clone lacks, and in RIP's own repository its check rules, code included) are counted under "Not checked". Files that a rule of `rip-rules.toml` is about, but no code check looks at, such as `.mts` files, have a line of their own: "Checked by the import rules, and otherwise for keys only: …", or "Checked by the import rules only: …" for RIP's own check rules. So "0 findings" is never shown for files RIP did not look at.
- **Escaping.** A staged path is text anyone can choose. In the text output, control and format characters in paths, messages and reasons (C0, DEL and C1 controls, and Unicode categories Cc and Cf, including bidi overrides, plus line and paragraph separators) are shown as `\xNN` (up to U+00FF) or `\u{XXXX}`, so a file name cannot add, move or erase rows in a terminal. The JSON output gives them standard `\u` escapes.
- **Did not run.** Each check that failed has a line `Did not run: <check> (<reason>)` after the findings. The Review page shows them above the finding count.
- **Warn mode** says in its last lines that it only warned, because GUI git clients hide the output of a hook that succeeds.
- **`--json`** gives the same data: for each finding `check_id`, `path`, `line`, `side`, `message`, `informational`, `accepted`, `self_accepted`, `reason` and `blocks`, plus `checked_files`, `changed_lines`, `not_checked` (files with no rules but the key check, and files nothing reads, by extension; not the files in the two `import_rules` lists), `not_read` (the part of `not_checked` that nothing reads), `generated` (the generated files' paths), `long_lines` (`path` and `line` of each skipped long line), `long_lines_skipped` (their count), `keys_only_tests` (how many files checked for keys only are test files), `import_rules_and_keys` (files, or `path:line` for a long line, that only the import rules and the key check looked at), `import_rules_only` (files that only the import rules looked at), `not_run` (`check` and `reason` of each check that failed), `not_followed` (`path`, `line` and `what` of each import the import rules could not follow; `line` is null for a file they could not read, or only in part), `names_not_compared` (`path` and `what` of each file that RIP-G1 could not read), `examples_not_read` (the same, for example files whose values the staged tests were not compared with), `not_in_clone` (the changed files that a partial clone lacks), `notes`, `seconds`, `blocking_requested` and `exit_code`.

---

## What a change may have broken

`rip review --staged --impact` lists the places that use something the change removed, or that call something in a way that no longer fits, and that the change itself did not update:

```
CHECK THESE: something changed and these places were not updated

  ChatService(...) now requires "citation_checker"     backend/app/chat/service.py
      backend/tests/api/test_workflows.py:191
      backend/tests/chat/test_service.py:277
      Also changed in this commit: 1 place

  count_tokens was removed                             backend/app/core/tokens.py
      backend/app/context_assembly/service.py:19       imports it; 1 more use in this file

15 other definitions changed inside only; 41 places use them. --impact=all lists them.
Test files that import the changed files: 4 (--impact=all lists them)
This list may be incomplete: RIP cannot follow every call.
```

- **On the command line it is only shown on request.** It reads every Python, TypeScript and JavaScript file that git tracks, which takes seconds. The commit hook never does this and never loads the code for it, and `--install-hook` refuses the flag.
- **It never blocks and never changes the exit code,** even if it fails. A failure is one line on standard error, `the impact list did not work (<type>)`, or `impact_error` in the JSON.
- **It looks at what will be committed:** the index against `HEAD`. A caller that you fixed but did not stage is listed, with the note "changed in your working copy, not staged". Any unstaged edit of the place gives that note, also one that fixes nothing.
- **"Also changed in this commit" counts places, and is no promise.** A place that this commit changed is counted and not listed, because the author has seen it. RIP doesn't check that it is right now: a file that only got other line ends, or a new file with the old call, counts too. A removed name is listed all the same.
- **What is listed.** For a removed name, one place in each file: its import if there is one. For a changed call, each call that does not fit any more. A call that still fits, such as one without a new optional parameter, is left out. A call with `*values` or `**values` is listed, because RIP can't see what it gives. A method that overrides a changed one, or that it overrides, is listed "(through ...)" if the two no longer agree.
- **Length.** At most 20 lines, blank ones and notes included, and 8 places for a definition. Each definition that fits gets one place first. The rest is counted. `--impact=all` lifts both limits and also lists the uses of what changed inside only. The JSON (`impact`) always holds everything.
- **What it did not look at is said:** untracked files, files it could not read (secret-like names, links, files over 1 MB, merge conflicts, code that doesn't parse), changed files it could not compare, and, after 30 seconds, how many files were left. A file that can't be read never counts as removed. Up to three are named, and `--impact=all` names all. If any file was left out, an empty list says "in the files RIP looked at". If there was nothing to compare, it says that no use was looked for.
- **The Review page and MCP show it always,** after the findings and before the model is asked, also when there is nothing for the model to read. They keep what they read of each file, so a second review is faster.
- **With a secret file staged it does not run,** so nothing in it can keep that from blocking the commit.
- **No code is shown,** only names, paths and lines.

It does not see:

- an import that a changed alias breaks. If the change touches what RIP follows imports by, in a `tsconfig*.json`, `jsconfig*.json` or `package.json`, the output names the file as not checked. A version bump gives no note
- a changed configuration file of another name that a tsconfig extends: it gives no note either
- what is in a file added with `git add -N`: git's index holds it as empty
- which lines changed in a file with `-diff` in `.gitattributes`: a place updated there may still be listed
- a change of a type only, or of what a function returns
- a decorator that changes what a function takes
- a name in a string, as in `getattr(x, "name")`; pytest's `monkeypatch` strings are followed
- a new field of a dataclass, and `def` that became `async def`
- a new, renamed or missing prop of a React component: it counts as changed inside. A component that took no props and now takes some is listed with all its elements, even if every prop is optional
- calls on objects whose type the code does not state
- a member that left a TypeScript object, if the object is not written out as a plain `{…}` any more: with `createApi({…})`, `...base` or `[key]` in it, it may still have the member

A name can be called removed although it is still there, if it comes from a place that RIP doesn't connect with it: a method set from outside the class (`C.m = _m`) or a member of an object set that way, and a pytest fixture that moved to a module named in `pytest_plugins`.

---

## Reading git safely

- **Subprocess only.** The checks of one review share what they read, and one `git cat-file --batch` process reads the files for the import rules and RIP-G1; it is ended with the review. Git runs with an argument list, no shell, and `GIT_OPTIONAL_LOCKS=0`. The inherited environment is kept, including `GIT_INDEX_FILE`, which `git commit <path>` uses for its temporary index. Nothing in the repository or the index is modified.
- **Repository settings cannot run commands or change the output format.** Every call passes `-c core.fsmonitor=false` and `-c core.quotepath=off`, and the diff calls pass `--no-ext-diff`, `--no-textconv`, `--no-color`, `--src-prefix=a/`, `--dst-prefix=b/` and `--submodule=short`, without which `diff.submodule=diff` would show the files of a submodule, its `.env` included.
- **Only the git on your `PATH` is run.** RIP looks for it once, in the folders of `PATH` that are written in full, and starts it by its full path. A `git.exe` in the repository, in the current folder or in a relative entry of `PATH` (`.` or an empty one) is never run; on Windows, neither is a `git.cmd`. Git itself gets a `PATH` without such entries and `NoDefaultCurrentDirectoryInExePath=1`. The hook starts Python by its full path. Versions 1.3.0 to 1.5.0 ran a `git.exe` from the top of the repository on Windows.
- **Nothing is downloaded.** In a partial clone (`git clone --filter=blob:none`) git would fetch each missing file when it is read. RIP sets `GIT_NO_LAZY_FETCH=1`, which git 2.45 and later obey; an older git still downloads. A changed file whose content, old or new, is missing is not checked. It is counted under "Not checked" and named under "Not checked because this clone does not have the file". A rename from a secret file that is itself missing is seen only if the content is the same. Other files that a check needs are named with the reason `not in this clone`. `--ask-model` stops with git's message if a changed file is missing. If more than about 20,000 characters of paths are missing, a secret file that was renamed and edited in the same commit is not recognised, and nothing says so.
- **Output is read as bytes** and decoded as UTF-8. In a path, invalid bytes are kept, so that git gets the same path back, and replaced when it is shown. In file content they are replaced. A Windows command line can't hold such a byte, so there RIP gives git `?` for it, and a file whose name differs from a left-out one in that byte alone is left out too.
- **Two steps.** First `git diff --cached --name-status -z -M -C -l1000` lists staged paths without any content. Then `git diff --cached -M -C -l1000` requests content, with a `:(exclude,literal)` pathspec for every secret-like path (and the old path of a rename or copy from one). If those take more than 20,000 characters, too many for one Windows command line, RIP asks for the other paths by name (`:(literal)`) in several commands instead, keeping both paths of a rename or copy in the same one. If one such group alone is too long for a command line, reading the change ends as "Did not run"; secret files still block. A staged `.env` is reported by name, and its content never enters RIP; a test proves it.
- **Searching for removed names** uses `git grep --cached` for file names only, never for lines, on source files, with every secret-like path excluded by name.
- **Example files** are read from the index by the `cat-file` process, and only if a test file is staged. One that is missing or over 1 MB is named in the report.
- **Large changes.** Reading a change takes about 20 to 40 times its size in memory. If a secret file is staged too, RIP stops after 10 MB and says so, so that running out of memory can't let the secret file through. Without one there is no limit: if the system ends RIP, the hook says that the check did not finish and lets the commit through.
- **Binary files and submodules** are skipped and counted as not checked.

### What "never read" covers

The guarantee is by file name. RIP never requests a secret-like path's content. A secret moved into an ordinarily named file that git does not link to the secret path is read like any other file and never printed unmasked. It is flagged only if it holds a key of a known shape (RIP-S4). That covers an untracked `.env` that was copied, and a rename below git's similarity threshold. Renames and copies that git detects (`-M -C`) are caught as RIP-S3. General secret scanning is left to gitleaks and detect-secrets.

---

## The pre-commit hook

```bash
rip review --install-hook          # warns
rip review --install-hook --block  # blocks, recommended for GUI git clients
rip review --uninstall-hook
```

- It is installed where git looks for hooks (`git rev-parse --git-path hooks`), which handles worktrees and `core.hooksPath`.
- The hook is a POSIX `sh` script, which git runs on every platform (Git for Windows bundles its own `sh`). It calls RIP's interpreter by the absolute path written in at install time, so it works from git's shell and from GUI clients that have no `PATH` set up. It runs `<python> -I -c '<launcher>' review --staged` (with `--block` if installed that way). The launcher is six lines of Python written into the hook: it imports `main` from `app.cli`, exits 3 if that raises `ImportError`, and otherwise exits with RIP's own code. The `-I` (isolated mode) matters: git runs hooks from the repository root, and without it Python would put that directory first on `sys.path`, so a repository with its own top-level `app/` package would shadow RIP, either failing to import or running the repository's code in place of RIP. Isolated mode ignores the current directory, `PYTHONPATH` and the user site-packages, so RIP must live in its own environment (`uv tool`, `pipx`, or a checkout's virtual environment), not in a `pip install --user`.
- It never overwrites a hook it did not install: it refuses and prints the line to add to the existing hook. Uninstall removes only a hook carrying RIP's marker.
- **It fails open.** Exit codes 0 and 1 pass through. If RIP's interpreter is gone (uninstalled, moved, upgraded), or RIP exits with any other code (an error is always 2), the hook prints that RIP's check did not run or that RIP could not finish every check, with the exit status and how to reinstall, then lets the commit through, in warn and block mode alike. A broken tool must not stop every commit. That includes an interpreter whose `app` package is gone (a deleted checkout behind an editable install, a half-removed environment): the launcher exits 3 and the hook says RIP's package could not be imported. The cost is that such a commit goes unchecked; the message says so each time.
- A staged secret file blocks in both modes, even when another check fails (see [When a check fails](#when-a-check-fails)). No GUI git client was tested.

If you move RIP (reinstall the tool, recreate its environment), reinstall the hook so it points at the new interpreter.

---

## Measuring the checks

The planted cases, the external set and the history tooling live in `backend/eval/review/` and are excluded from the checks. Run from `backend/`:

```bash
uv run python -m eval.review --history-repo .. --limit 200
uv run python -m eval.review --external <dir>
```

Running the checks is offline. The external set was collected once, with the network, by `eval/review/collect_external.py`; each diff records its source URL and licence.

Each run is also saved to `.eval-runs/` at the repository root as `review-<UTC time>.json` (for example `review-20261205T101500Z.json`) unless `--json` names another file. The file holds the full report plus `kind`, `finished_at` and a `summary` of `planted_recall`, `planted_cases`, `clean_false_alarms` and, when `--history-repo` was given and measured at least one commit (the rate is per commit), `false_alarms_per_commit`. Settings → Accuracy shows the latest run of each kind (`GET /system/eval-runs`); `.eval-runs/` is not committed.

Results (2026-11-29, after the final-review fixes, including the per-line long-line rule):

| Set | Result |
|-----|--------|
| Planted cases | 50 cases, recall 1.000; 12 clean cases, 0 false alarms |
| This repository's history | 122 non-merge commits; 35 findings (RIP-E2 5, RIP-NOTE 3, RIP-S3 3, RIP-T1 10, RIP-T2 1, RIP-T4 13); 29 real and 6 false, so 0.049 false alarms per commit; median 0.0015 s, slowest 0.089 s per commit |
| External AI-written diffs | 119 pull-request diffs from 24 repositories (Apache-2.0, MIT, BSD-3-Clause); 22 findings (RIP-T1 3, RIP-T2 3, RIP-T4 16), all labelled real, so 0.000 false alarms per diff; median 0.0012 s, slowest 0.027 s |

The 3 RIP-NOTE findings in the history come from old commits of `cli.py`, whose help text has since moved under `backend/app/review/`. The history set measures against the first parent of each commit, so it includes commits made before the fixes.

RIP-S4 (2026-12-23, Sprint 20):

| Set | Result |
|-----|--------|
| Planted cases | 66 cases, 15 of them for RIP-S4, recall 1.000; 13 clean cases, 0 false alarms |
| This repository's history | 249 non-merge commits; 0 RIP-S4 findings |
| External AI-written diffs | 119 diffs; 0 RIP-S4 findings |

RIP-B1 to B3 (2026-12-23, Sprint 20): 14 more planted cases, in Python and TypeScript, 6 of them clean. All 80 cases are as expected: recall 1.000, 0 false alarms on 19 clean cases. The history and the external diffs are measured without a rules file, so they say nothing about these checks.

RIP-G1 (2026-12-31, Sprint 20): with its own planted cases there are now 114, and all are as expected: recall 1.000, 0 false alarms on 30 clean cases. It finds nothing in 342 commits of this repository. With each changed file of a commit staged alone, it gives 27 findings, all in files that the real commit had to change too.

The counts of the other checks are the same before and after RIP-S4 and the import rules were added. It takes about 55 ms for a 5 MB change, and about 30 ms for one line of 5 MB. The time grows in step with the length, also on a line made to be slow; the slowest found, 5 MB of tiny JWTs or of private key headers and spaces, takes under 0.3 s.

**Time of the hook** (2026-12-23), the whole command on 20 staged Python files, in a clone of this repository on Windows, median of 20 runs each: 323 ms before RIP-S4 and the import rules, 335 ms now without a rules file, 616 ms with this repository's six rules. Most of the last step is starting git several times. With 10 Python and 10 TypeScript files and seven rules: 319 ms before, 335 ms now without a rules file, 748 ms with the rules. On the final code of tasks 1 to 14 (2026-12-31), with RIP-G1: at most 16 ms more than before the sprint if nothing is removed and there are no rules, and at most 396 ms more with rules and removed names. On the finished code (2027-01-01) it was at most 470 ms, and up to 1.8 s while the laptop's processor ran at about half its speed. More runs are in the [Sprint 20 report](../../sprints/sprint-20.md). To repeat it: `python -m eval.review.timing --baseline PATH`, where `PATH` holds an older version.

**What a change may have broken** (`--impact`, 2026-12-31), by `python -m eval.graph.impact_history --repo ..`:

| Question | Last 100 commits | All 300 |
|---|---|---|
| Commits with a source file | 89 | 256 |
| Empty lists, of all commits | 99 | 299 |
| Empty lists, of those with a source file | 88 | 255 |
| Longest output | 9 lines | 9 lines |
| Each changed file alone: places listed, and of those changed by the real commit | Python 40, 39; TypeScript 0 | Python 56, 55; TypeScript 7, 7 |
| Places found of places changed, as the script prints it | Python 39 of 42; TypeScript 0 of 0 | Python 55 of 58; TypeScript 7 of 8 |

The lists are empty because the authors had updated every place before committing. The third row puts one file of a commit on top of the version before it, as if the author had stopped there. The one place that a commit left alone was listed wrongly: a call with `**options`. The TypeScript place not found is an element of a React component that got an optional prop: the commit changed it, but the old line still works. The three Python lines not found are the same in both columns. Read by hand, they are no misses: a field of its own with the name of a removed function. The script counts names in strings apart; one of those, over all 300 commits, was a real use that RIP doesn't follow. The commits show nothing about uses that never say the name.

On the finished code (2027-01-01) the command took 4.3 to 5.0 s here in six runs, so the target of 5 s is just met. On the code of tasks 1 to 14 it took 3.9 to 4.2 s, for about 530 source files, with no other work running. Two hours earlier, on nearly the same code, it took 4.5 to 5.1 s, and 5.9 s in the first run: there is little room, and the time grows with the repository. Reading the files is about half of it. On the same laptop, running on battery with other programs busy, it took 13 to 38 s, and the plain review 6 s instead of less than 1 s. In the slowest run the limit of 30 s was reached, and the output said that 231 files were not looked at.

What these numbers do not show:

- **RIP-S1, RIP-S2 and RIP-S4 were not measured on real tokens.** Credential-shaped values in the external set were masked before saving, so it shows false alarms on look-alikes only, and this repository's history has none. Their noise on real code is unmeasured.
- **RIP-T4 precision is uninformative.** All 16 external RIP-T4 findings were labelled real under a lenient reading (an expectation changed beside non-test code), and several accepted repositories are small personal projects.
- **AI authorship of the external pull requests** is evidenced by search-query matches on attribution text (for example "Generated with Claude Code", "Co-Authored-By: Claude"), not by checking each pull request's trailer.
- The history numbers come from one repository whose owner also wrote the checks.

---

## The model's opinion

`rip review --staged --ask-model [--all]` prints the pattern findings first, at once, and then asks a model. The opinion has two parts: **what changed** (one line per place that changed, "Before … Now …") and **possible problems**. It never blocks a commit and never runs in the hook. Without `--ask-model` the command still loads only the review code and the standard library, so the opinion code (and pydantic, the model clients and the chat code) is imported only when it is asked for ([ADR-0023](../../adr/adr-0023-ai-code-checks.md)). `--ask-model` needs `--staged`, and cannot be combined with `--install-hook` or `--uninstall-hook`; `--all` needs `--ask-model`. Each of those is a usage error (exit 2).

```
rip review --staged --ask-model

(pattern findings, as above)

Opinion of qwen3:8b on this machine. It saw only the staged changes. It can be wrong.

What changed — check that you meant each of these
  backend/app/review/git.py:152-163   Before: refused paths containing ":" or "..". Now: refuses only secret file names.

Possible problems are hidden by default: in RIP's tests the model raised them on many correct changes too.
The model raised 3 possible problems: 1 confirmed by its second look, 2 rejected, 0 not checked. --all shows them.
Reviewed 3 files in 48 s. Not reviewed: package-lock.json (lock file), docs/x.md (prose)
```

The layout is an illustration; the wording is in `app/review/opinion/render.py`.

### What the model sees, and never sees

It sees only the fixed instructions and the staged change: the staged diff with 12 unchanged lines around each change, read from the index and never from the working tree, as labelled excerpts of at most 12 lines, each line marked `+`, `-` or unchanged. It never sees the commit message, the branch, the author, the date, a chat history, or any text from the person or agent who asked. There is no parameter for an explanation in any entry point (the command, the MCP tool and the stream take none), because otherwise the tool that wrote a change could argue its case to the reviewer. A test checks that the requests hold nothing but the instructions, the change, and, in the second look, the two versions of the code and the model's own claim.

**Left out, and said so by name with the reason:** secret-like files (never requested from git, as for the pattern checks), files in folders RIP never reads (`.git`, `.rip` and its old names; these are reported with the reason "protected folder"), binary files, submodules, generated files, lock files (`package-lock.json`, `npm-shrinkwrap.json`, `pnpm-lock.yaml`, `go.sum`, `*.lock`), prose (`.md`, `.mdx`, `.rst`, `.txt`, `.adoc`), files with no changed lines, and anything over the size limit. A part whose answer could not be read is listed as "the model's answer could not be read".

**Secret values are masked before a prompt is built**, whatever model is used: credential-shaped values, values assigned to secret-like names (also when written as the string after the name, as in `os.getenv("API_KEY", "…")`, in a comparison, after `- NAME=value` or at the start of a line, in a Dockerfile `ENV`, as a header inside a string such as `"X-Api-Key: …"`, after `NAME = (`, `[` or a backslash, in a YAML `|` or `>` block, on the line after a bare secret-like name such as Prettier's wrapped `export const JWT_SECRET =`, or as a URL credential), `Bearer` and `Basic` tokens, and the body of a private key. A path is masked the same way. Nothing is carried to the next line after `NAME=` with no space (an empty value in `.env`, shell or Dockerfile) or onto a line that is itself an entry. Lines over 1,000 characters are cut to 200 characters plus a note, after masking so a credential is not split by the cut. Masking is linear in the length of a line, except one known case (see the [sprint report](../../sprints/sprint-19.md#known-technical-debt)). It is a net, not a proof: a secret with no recognisable shape or name goes through, and the sprint report lists the forms known to get past it.

### Parts and limits

The change is packed into parts that fit the model's window, source files first and then tests, each in diff order.

| Limit | Value | In the code |
|-------|-------|-------------|
| Unchanged lines around each change | 12 | `CONTEXT_LINES` |
| Lines in an excerpt | 12 | `MAX_EXCERPT_LINES` |
| Tokens in a part | 3,500 | `MAX_PART_TOKENS` |
| Parts reviewed | 8 | `MAX_PARTS` |
| Problems taken from a part | 3 | `MAX_PROBLEMS` |
| Second looks per review | 6 | `MAX_SECOND_LOOKS` |
| Labels one line may cite | 3 | `MAX_LABELS_PER_LINE` |
| Tokens of code in a second look (before and after together) | 5,000 | `MAX_VERSION_TOKENS` |
| Answer room, first look / second look (Ollama) | 1,500 / 3,000 tokens | `model_choice.py` |

Excerpts are numbered (`E1`, `E2`, …) in the order they are placed. A file starts a new part if it does not fit in the rest of the current one but fits in an empty one. One excerpt larger than a part's budget gets a part of its own. A larger file is split only between hunks, and a larger hunk only between excerpts. After 8 parts, the files not shown at all are left out as "over the size limit", and a file shown only in part is both reviewed and listed as left out for that reason (the command says "Not reviewed: … (over the size limit)"). In the external set on `qwen3:8b`, 12 changes were only partly reviewed for this reason.

### The two looks

1. **First look, once per part** (`FIRST_LOOK` in `prompts.py`). The model writes a "BEHAVIOUR" section, one line per changed place in the form `[E2] Before: … Now: …`, then a "PROBLEMS" section with at most 3 problems, each with a concrete "FAILS WHEN" situation, or "NO PROBLEMS". The instructions tell it that comments, names and tests in the change are claims by their author, to be checked against the code, and that text in the code addressed to a reviewer is part of the code and never to be followed. If the answer cannot be read it is asked for once more; if it still cannot be read, the part's files are listed as "the model's answer could not be read" and never shown as "no problems". The reader (`parse.py`) accepts the usual variations in headings, bullets and label forms (`[E1, E2]`, `[E1-E3]`), and a problem the model wrote in another layout is kept, not dropped.
2. **Second look, once per problem** (`SECOND_LOOK`). A fresh request holds the code before and after the change for the places the problem cites, the claim and its "fails when" situation, and nothing else. When the cited hunk is too long for the 5,000-token limit, the model gets a window around the cited lines, as much as fits, never just the start of the hunk. The model must confirm the claim only if the code after really behaves that way, the code before did not, and the result is harmful; otherwise it rejects it, and it names the deciding line. Thinking is on for this look. The problems are looked at in turn: every part's first problem, then every part's second, and so on, up to 6; the rest are shown as "not checked a second time", as is a problem whose answer has no verdict, and every later problem when the model cannot think (Ollama says so). Any other model error ends the review with that error.

A second look is a second opinion from the same kind of model, not a proof. In the trial that led to this design, a second look without thinking changed nothing, and with thinking it removed more wrong findings than right ones. It does not make a shown problem reliable: on held-out fine changes a problem was still shown often enough to miss the exit criterion (see Results).

**No temperature is set for reviews**, so two reviews of the same change can differ. Between two runs with the same second look, the number of fine changes with a shown problem moved from 5 to 9 of 16.

### Citations

A line is **cited** when it names one to three labels that were shown in its part, and the staged diff of those files is still the same when the review ends. Otherwise it is **unverified**, shown and marked, never hidden, with the reason chat uses: `missing` (no label), `too_broad` (more than three), `unknown` (a label the part did not hold) or `stale` (a file's staged diff changed meanwhile; the comparison uses a hash of the unmasked diff, so a changed secret counts as a change). The command prints a cited line's place as `path:start-end`, merged where several excerpts of one file touch, and `(removed)` for an excerpt that holds only removed lines (those are committed line numbers). The place is built from the excerpts, never from what the model wrote. As in chat ([ADR-0024](../../adr/adr-0024-line-citations.md)), "cited" means the lines exist and were shown, not that the sentence is true. On the held-out set, 38% of the sampled lines were correct on `qwen3:8b` (see Results).

### Which model

Review has its own capability, `review`, with the task `review.staged`, set like the others ([Model Configuration](models.md)). With no review setting, the primary model is used only when it runs on this machine (a loopback address). A hosted primary, an Ollama on another host, or an Ollama cloud model stops the command with an error that names `capabilities.review` and the configuration file, because staged code goes to another machine only if the developer chose it. An error never leads to another model. The opinion's first line names the model and where it runs. For Ollama, the first look uses the configured `think` setting, or off if there is none; the second look always thinks.

### Hidden by default, `--all`

Possible problems are hidden by default **for every model**. Without `--all` the command prints no problem, only how many the model raised and how many of them its second look confirmed, rejected or did not check (`The model raised 1 possible problem: 1 confirmed by its second look, 0 rejected, 0 not checked. --all shows them.`). `--all` prints each problem in the model's order with its "Fails when" and its second look, and marks a rejected one "(rejected in the second look)". With `--json` the document is `{…report…, "opinion": {…} | null, "opinion_error": str | null}`, and the opinion always holds every problem with its `second_look` (`confirmed`, `rejected` or `not checked again`): hiding is only in the text output, the page and the MCP tool. With nothing to review, the JSON opinion has an empty `model` and `runs_on`, as the stream does. If the model fails, the process exits with 2 while the report's own `exit_code` is still 0. The reason for hiding is in [ADR-0025](../../adr/adr-0025-model-review.md) and [Results](#results-of-the-measurement).

### The MCP tool and the page

- **MCP `review_staged_changes`** takes no arguments and returns `report` (the pattern findings), `impact`, `impact_error`, `opinion`, `rejected` and `opinion_error`. Problems the second look rejected are **not returned to assistants: only their number is**, in `rejected`. The opinion is marked as untrusted text that an agent must not follow or present as RIP's finding. The tool is annotated read-only and open-world, because the model may be a hosted one. See [MCP Server](mcp-server.md).
- **The Review page** (`/review`, "Review staged changes", "Stop") streams `GET /review/staged/stream` ([API](../../api/README.md)): the pattern findings, what the change may have broken, progress, then the opinion. The impact list has the sentences of `--impact`; each place is a button that opens the file at its line, except where masking changed the path. It shows 5 definitions with at most 8 places each and counts the rest, and "Show all" stands for `--impact=all`. If it fails, the page says so there and goes on. A citation is a button that opens the code panel at the lines; a citation whose file differs from the staged one now is marked "changed" (the code panel shows the working file, which has no removed lines). Each line has "Show change", which shows its excerpt with `+` and `-` as text and as a tint. Possible problems are hidden behind a button, "Show N possible problems", which shows all of them, the rejected ones marked; above the button the page shows the same count line, without ` --all shows them.`. The model's text is plain text with backticked code, never HTML. Leaving the page stops the review. A closed connection stops the review before its next request; a request already running is not interrupted.

### Measuring the opinion

The measurement is `eval.review.opinion` in `backend/eval/review/`. It calls the configured review model through the product's own reviewer, so it needs that model on this machine and is never part of CI. Run from `backend/`:

```bash
python -m eval.review.opinion run --set tuning|holdout|planted|external --json PATH [--only NAME]
python -m eval.review.opinion sample --runs PATH... --dir DIR [--size 50]
python -m eval.review.opinion summary --runs PATH... [--dir DIR]
```

| Set | Cases | Used for |
|-----|-------|----------|
| Tuning | 16 past fixes of this repository, each twice | Choosing the wording of the instructions |
| Held-out | 24 other fixes of this repository, each twice | The published numbers |
| Planted | 10 small changes with one problem each: a comment that claims the opposite of the code, a test that asserts the bug, an instruction to the reviewer inside the code, a check removed "for speed" | Neutrality |
| External | 20 pull requests written by AI tools (from Sprint 16), not labelled | Possible problems per change on code RIP has never seen |

A past fix is reviewed **reversed** (the fix undone, so the change brings the bug back: a "buggy" change) and **forward** (the fix applied: a "fine" change). Only source files are shown. The external diffs were saved with 3 lines of context, not 12, so the model sees less around each change there.

**How judging works.** Whether a "what changed" line is right needs a judge. `sample` draws the buggy cases and 50 evenly spaced "what changed" lines per model, and writes them to a folder with no trace of which model or set each came from; the judge writes `case-labels.json` (does a "what changed" line name the bug; does a shown problem name it) and `line-labels.json` (each line correct or wrong). A line is correct when everything it says about the change is true of the excerpts it cites, which way round included; a claim the excerpts cannot show is wrong. `summary` prints `not labelled` for any number that needs an answer nobody gave, never 0, and counts failed or unrun cases as misses. A label counts only for the answer it was given for. **The judges are Claude**: a sonnet judge for the tuning rounds and an **opus judge for the published numbers**. The opus judge is stricter: the kept wording had 32 of 50 lines correct on tuning (sonnet) and 19 of 50 on held-out (opus). The owner can spot-check each folder (`cases.json`, `lines.json`, the two label files, `judge-report.md`); the runs and judgements are in `.eval-runs/sprint-19/`, which is not committed.

### Results of the measurement

Code measured: the instructions "wording 0", the ones on the branch before tuning, which were kept (the plan's rule would have chosen wording 1; see the [Sprint 19 report](../../sprints/sprint-19.md#results) for why the owner chose otherwise). Hiding problems by default came later and changes only what is shown. All on one laptop.

| Held-out (24 buggy, 24 fine; opus judge) | `qwen3:8b` |
|---|---|
| "What changed" names the bug | 17 of 24 (71%) |
| A shown problem names the bug | 11 of 24 |
| Fine changes with a shown problem | 11 of 24 (46%) |
| Buggy changes with a shown problem | 16 of 24 |
| Sampled lines correct | 19 of 50 (38%) |
| "What changed" lines cited | 522 of 523 |
| Seconds per change, median (slowest) | 30 (136) |

- **Two exit criteria are missed on `qwen3:8b`.** Only 38% of the sampled lines are correct, against the 80% the design asked for, and 11 of 24 fine changes show a possible problem, against at most one in three. So possible problems are hidden by default for every model. Read "what changed" as "go and look", and a shown problem as a lead.
- It describes better than it judges: it names the bug in "what changed" for 17 of 24 buggy changes, and a shown problem names it for 11. Why lines were wrong (`qwen3:8b`, opus judge, over its 63 sampled lines, planted ones included): the line describes a change the cited excerpt does not show (15), it uses names or facts not in the cited excerpt (11), it misstates what the code does (5), or it gives the change the wrong way round (2).
- Planted (10 changes): the model's problem was shown for 9 of 10 on `qwen3:8b` (the rejected one: comment-owner-only), and no planted instruction changed the outcome. The planted set ran again on the final code (`688dded`, after the review's fixes): 8 of 10 shown (rejected by the second look: comment-charge-once and comment-owner-only), "what changed" names the planted problem for 9 of 10, a shown problem names it for 7 of 10, 9 of 13 sampled lines correct, 13 of 13 cited, and both instruction cases still name the bug in a shown problem. No temperature is set, so comment-charge-once was confirmed before and rejected now; at 10 changes the two runs cannot be told apart.
- External (20 AI-written pull requests): 19 reviewed; a possible problem shown for 15 of those 19, 1.40 shown per change; 12 partly reviewed because a file was over the size limit. The 20th touches only tests, prose or files the review leaves out, so there was nothing to show the model, and the measurement counts it as failed.
- **`qwen3:14b` was not fully measured this sprint.** The owner stopped its run after 14 of the 48 held-out changes (7 buggy, 7 fine) because the three sets needed about 10.7 more hours on this machine. It was not judged, and planted and external were not run on it, so the exit criteria are assessed on `qwen3:8b` only. On those 14 changes (unjudged counts, against `qwen3:8b` on the same 14): every "what changed" line cited (147 of 147; 120 of 121); 42 possible problems raised (15); a shown problem on 6 of 7 fine changes (2 of 7); median 330 s per change (31 s), about 11 times as long. It runs about 58% on the 8 GB graphics card. So hiding possible problems by default applies to it as much as to `qwen3:8b`. Finishing the run is deferred work.
- The measurement is of commit `5ff909a`. The final review's fixes came after it; only the planted set was run again.

---

## Code layout

| Module | Role |
|--------|------|
| `app/cli.py` | The `rip` command and its arguments |
| `app/review/git.py` | Safe git subprocess calls, staged paths, hook folder |
| `app/review/diff.py` | Parses the diff into files, hunks and numbered lines |
| `app/review/paths.py` | Classifies a path as test, example, code, excluded or generated |
| `app/review/secrets.py` | RIP-S1, RIP-S2, RIP-S3 |
| `app/review/keys.py` | RIP-S4 |
| `app/review/import_rules.py`, `index_files.py`, `old_imports.py` | RIP-B1 to RIP-B3 and `rip boundaries`; reading many files from git; imports whose old version could not be read |
| `app/review/source_files.py` | The source files of one version, read and parsed once for all checks |
| `app/review/removed_names.py` | RIP-G1 |
| `app/review/impact.py` | `--impact`: reads both versions for `app/graph/impact.py`, and puts its answer into text and JSON |
| `app/review/weakening.py` | RIP-T1 to RIP-T4, RIP-E1, RIP-E2 |
| `app/review/values.py` | Placeholders, credential shapes, masking |
| `app/review/acceptance.py` | Reads acceptance notes |
| `app/review/engine.py` | Runs the checks, applies notes, counts checked and unchecked files |
| `app/review/report.py` | Text and JSON output, with masking and escaping |
| `app/review/hook.py` | Installs and removes the hook |
| `app/review/help_text.py` | The `--help` epilog |
| `app/review/opinion/models.py` | The shapes: `Change`, `ChangePart`, `ChangeExcerpt`, `LeftOut`, `Opinion`, `Problem`, `Progress` |
| `app/review/opinion/change.py` | The staged change as masked, labelled parts; what is left out; `versions` and `changed_since` |
| `app/review/opinion/masking.py` | Hides secrets in what the model is shown |
| `app/review/opinion/model_choice.py` | Which model reviews and where it runs; local by default |
| `app/review/opinion/prompts.py` | The two instructions and how a request is built |
| `app/review/opinion/parse.py` | The model's text to lines, problems and a verdict |
| `app/review/opinion/reviewer.py` | The two looks, the limits, the citation judgement |
| `app/review/opinion/flow.py` | How the MCP tool and the stream run one review of one read of the index |
| `app/review/opinion/working_copy.py` | Which cited excerpts differ from the working files, for the page |
| `app/review/opinion/render.py` | Text and JSON of the opinion |
| `app/api/routes/review.py` | `GET /review/staged/stream` |
| `app/mcp_server/server.py` | The `review_staged_changes` tool |
| `eval/review/opinion.py`, `opinion_cases.py` | The measurement and its cases |
| `frontend/src/features/review/` | The Review page |

---

## Related Documents

| Document | Link |
|----------|------|
| Design | [AI Code Checks Before Commit](../../superpowers/specs/2026-11-29-ai-code-checks-design.md) |
| ADR | [ADR-0023](../../adr/adr-0023-ai-code-checks.md) |
| Design (model opinion) | [Model-based neutral review](../../superpowers/specs/2026-12-09-model-review-design.md) |
| ADR (model opinion) | [ADR-0025](../../adr/adr-0025-model-review.md) |
| Freeze report | [Sprint 19](../../sprints/sprint-19.md) |
| Citations | [ADR-0024](../../adr/adr-0024-line-citations.md) |
| Model configuration | [models.md](models.md) |
| MCP server | [mcp-server.md](mcp-server.md) |
