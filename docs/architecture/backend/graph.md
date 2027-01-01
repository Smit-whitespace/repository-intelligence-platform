# Code Graph

> **Status:** Implemented: the Graph tab, review, the API and MCP use it
> **Sprint Introduced:** Sprint 20
> **Last Updated:** Sprint 20
> **Reading Time:** 8 minutes
> **Audience:** Backend contributors
> **Prerequisites:** [Workspace](workspace.md)
> **Related ADRs:** ADR-0001
> **Next Reading:** [Review](review.md)

---

## Executive Summary

The graph answers one question for Python, TypeScript and JavaScript: **which places use this function, class, method or value?** It is built from the text of the files alone. Nothing of the project is run, installed or imported, and no model or network is used.

It follows one principle: **a wrong use is worse than a missed one.** Where the code does not say what a name stands for, or says two different things, the graph lists nothing. So a list of uses can be incomplete, and every surface that shows one ends with the sentence in `graph/wording.py`. RIP never says that nothing uses something.

The code is in `backend/app/graph/`. Design: [Code graph, import rules and keys](../../superpowers/specs/2026-12-22-code-graph-design.md).

---

## How it is built

```
path -> text (from the workspace, or from git's index)
      |
      |  one file at a time; kept as long as its text is the same
      v
Reader            python_reader, typescript_reader     FileSyntax: definitions, imports
Walk              python_walk, typescript_file         every place that names something
      |
      |  all files together
      v
Resolver          resolver, typescript_paths, aliases  import -> file of the project
Uses              python_uses, typescript_uses         place -> definition
      |
      v
Snapshot          snapshot, overrides                  questions and answers; never changes
      |
      v
Service           service                              one graph per open project
```

1. **Files to syntax.** Python's own `ast` parses Python, `tree-sitter` parses TypeScript and JavaScript. The result, `FileSyntax`, has the same form for every language: definitions, imports, exports.
2. **Names within a file.** One walk follows the language's scope rules and notes each place where a name is used, with what this file alone says of it: "the member `get` of what `./api` exports as `api`". This is the slow part, so `Readings` keeps it by path and content.
3. **Resolver.** It leads an import to a file by looking the name up in the list of paths, through `__init__.py` files, re-exports and the aliases of `tsconfig.json`. Import rules use the same resolver.
4. **Uses.** The notes of all files are joined: imports to the defining file, methods through the types that the code states, members through base classes.
5. **Snapshot.** `build_snapshot(files, readings)` gives an immutable object. Uses through overrides are worked out only when asked, since there can be very many.
6. **Service.** `CodeGraphService` builds the graph of an open project in a background thread. A request waits up to 15 seconds and then gets a part, with `missing` saying that files are left out. The part does not grow while the files are still being collected. While they are then parsed, it is made again from time to time, after at least five times as long as the last one took, so `missing` goes down and the lists grow. `reading` says whether a later request will get more. It is false for a project over the file limit and after a reading that failed or hung, so nobody waits for ever. A reading hangs when the project gives no new file for 120 seconds; one that is only slow is never given up. Once there is a whole graph, files are looked at again after 2 seconds, and a request waits up to 5 seconds for the newer graph before it gets the last one, marked `outdated`. With `since` only a reading that began after that moment counts: a running one is waited for and then one more is started, within 15 seconds together. The MCP tools always ask so, and the route does for a file or name that the graph does not know.

The readers, the resolver and the rules are **light**: the commit hook loads them, so they use the standard library only. `tree_sitter` is loaded when the first TypeScript file is read. Without it, those files are in `not_read` and Python works as usual.

### Asking

| `Snapshot` | Gives |
|---|---|
| `uses_of(key)` | Who uses a definition, ordinary code before tests |
| `uses_in(path)` | What a file uses, from top to bottom |
| `related(key)` | The methods this one overrides, and those that override it |
| `importers_of(path)`, `imported_by(path)` | The files that import a file, and those it imports, also where no definition is used |
| `tests_importing(paths)` | The test files that import these files themselves |
| `not_read`, `partly_read`, `not_followed`, `missing` | What the answers above leave out |

A key is a file and a qualified name: `("backend/app/chat/service.py", "ChatService.chat")`.

---

## What counts as a use

**Definitions.** In Python: classes, methods, and the functions and values of a module. In TypeScript: the top-level names of a file, types and interfaces included; the methods of its classes; the members of a top-level object, as `api.get`. Functions inside functions, fields of classes and members of interfaces are no definitions.

| Kind | Example |
|---|---|
| `call` | `run()`, `new Store()`, `<Panel />` |
| `name` | `callbacks = [run]`, `@run`, `shop.size` for a property |
| `import` | `from shop import run`, `export { run } from "./shop"` |
| `base` | `class Shop(Base)` |
| `type` | `def f(shop: Shop)`, `let shop: Shop` |
| `test` | A fixture that a test asks for; `patch("app.shop.run")` |

- Making an object uses the class and, if one is written, its constructor, also an inherited one.
- A call has the line where it starts: in Python that of the called name, in TypeScript that of the whole expression.
- Giving a name a value is no use. Nor are a closing JSX tag and the `size` in `@size.setter`.
- **Through.** A call through a base class may run any override, so it counts for the overrides too, and a call of an override counts for the method it replaces. Such a use names that class in `through`.

---

## Limits

These are known and accepted. The docstrings of the modules named here add details.

**Python** (`python_uses`, `resolver`)

- The type of an object must be stated, or be clear from how it was made. Not followed: a union of two classes, a variable given two types, the parameter of a `lambda`, objects that another package's function returns, `getattr`.
- What Python calls by itself is no use: `__enter__` in a `with`, `__add__` for a `+`, `__len__` for `len()`. The measurement does not count these either.
- A class that fits a `Protocol` without inheriting it gets no uses through that protocol.
- `import *` is followed from an `__init__.py` to a module that has the name, not through a second `import *` in an ordinary module.
- In a folder without `__init__.py`, `import redis` beside a `redis.py` means that file, even if the installed package is meant.
- A very deeply nested file loses the uses of modules (`indexing.indexer.X`) past that depth, and is in `partly_read`. One that is too deep to parse is listed as not read.

**TypeScript** (`typescript_uses`, `typescript_paths`, `typescript_reader`)

- An object belongs to a class only if a type says so or it was built with `new`, not if a function returned it. An object that another file built and exports needs its type stated there.
- The use of an interface's member is not followed to the classes that implement it. `this` in an object is not followed.
- `module.exports`, `export =` and what `require()` gives are not followed, except in `import x = require("m")`.
- A name that an ordinary file imports and then exports is followed for uses, but the import rules follow it only through an `index` file.
- `vi.mock("m")` and `jest.mock("m")` are no uses.
- Code that the grammar cannot read is skipped, the rest is kept, and the file is in `partly_read`. In such a file, text can be taken for an import.
- A file that keeps the parser busy for more than 5 seconds of processor time is listed as not read. In practice only damaged code does.
- Not listed as definitions or exports: `namespace A.B.C`, `export = a`, `export import y = …`, and declarations inside an `if` or `try` at the top level.
- After `instanceof`, `=== false` and `try … finally` are not followed.
- Not followed to a class: `new this()`, `const T = S`, classes in namespaces or functions, and static fields that hold a class.
- A `tsconfig.json` that names a configuration the app does not read, such as one that git ignores, is said to name one that "is not in the repository". An `include` or `exclude` counts up to 1,000 patterns of 300 characters; the rest is listed as a problem.

**Both.** Uses never cross from one language to the other: a request from the frontend is no use of the route that answers it. A name built at run time is not found.

---

## How it is measured

```bash
cd backend
uv run python -m eval.graph --root .. [--node-modules PATH] [--json FILE]
```

The uses the graph lists are compared with what **mypy** and the **TypeScript compiler** find in the same files. They know far more types than the graph, so they are the reference, but they are development tools only: the graph itself never uses them. The command is offline and writes nothing into the repository it measures. mypy's cache is in a temporary folder, and mypy plugins are not loaded, since they could be code of the project.

- **A use matches** when file, start line and definition are the same.
- **Precision:** of the uses the graph lists, how many the reference finds too. **Recall:** of those the reference finds, how many the graph lists.
- **Needed:** 95% precision in each language. 95% recall for functions, classes, Python constructors and TypeScript top-level names, and 90% for Python methods used outside tests. The other rows are printed without a limit. The limits are at the top of `eval/graph/compare.py`.
- **A definition the graph fails to list** counts too: its uses are missed ones.
- **In neither number:** members of an object whose type the reference does not know, as in `def f(shop): shop.open()`, or whose class inherits from one it does not know, such as a class of a package that is not installed. The command prints how many there are, and how many have the name of a method the graph defines. **In code with few types the recall can look too high**, so read it together with that count.
- **Counted apart:** listed uses that the reference cannot confirm. For mypy these are imports, types, and the fixtures and strings of tests, so a missed import or annotation is not seen in the rows for functions and classes. In both languages, uses `through` an override. Also counted apart are uses of what the graph leaves out by design, such as fields and local functions, by kind.
- **Interface methods:** in Python, uses of a method of a `Protocol`. In TypeScript, calls of a member of an interface, which the graph does not list, so its recall there is 0.
- **Exit code:** 1 if a needed number is missed, else 2 if a language could not be measured (no mypy, `node` or `typescript`, one of them broke off, or a Python file cannot be parsed), else 0. The other language is measured all the same. A needed number without a single use prints "no cases" and is no miss.

**What the numbers do not say.** They hold for the repository measured. This one states nearly all its types, and its frontend has almost no classes; in a project with fewer types more uses are in neither number. A difference is not always the graph's mistake either: mypy skips code for other versions of Python, and TypeScript takes the members of a `Record` for no definition. The results are in the [report of Sprint 20](../../sprints/sprint-20.md).

---

## Key Files

| File | Purpose |
|------|---------|
| `app/graph/syntax.py`, `uses.py`, `edges.py` | The types: a file read, a use, an import followed |
| `app/graph/python_reader.py`, `typescript_reader.py` | Text to definitions and imports |
| `app/graph/python_walk.py`, `typescript_walk.py` and the files they name | What each name stands for within its file |
| `app/graph/resolver.py`, `typescript_paths.py`, `aliases.py`, `tsconfig.py` | Imports to files |
| `app/graph/python_uses.py`, `typescript_uses.py` | Uses across files |
| `app/graph/snapshot.py`, `overrides.py`, `service.py` | The joined graph, and one per open project |
| `app/graph/views.py` | `FileGraph`: the answer of `GET /workspace/graph`, `file_graph` and `find_usages` |
| `app/graph/star_groups.py` | Which of many files behind an `import *` have a name, without asking each |
| `app/graph/removed.py`, `guards.py`, `versions.py`, `python_lost_uses.py`, `python_star_names.py` | What a file no longer offers, who goes on without it, and uses of it that no import names, see [Review](review.md#removed-but-still-imported) |
| `app/graph/python_made_names.py`, `typescript_made_exports.py` | Files with names that their text does not show |
| `app/graph/rules.py` | Import rules, see [Review](review.md#import-rules) |
| `eval/graph/` | The comparison with mypy and TypeScript |

## Tests

| Path | Covers |
|------|--------|
| `backend/tests/graph/` | Readers, resolver, uses, snapshot, service, rules |
| `backend/tests/eval/test_graph_eval.py` | The arithmetic and matching of the measurement, on sets made by hand |
| `backend/tests/eval/test_graph_oracles.py` | A small project measured with the real mypy and TypeScript |
