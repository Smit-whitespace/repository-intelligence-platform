"""Planted cases: one known problem each, with a clean counterpart.

Every case is built in a temporary git repository and run through
``review_staged``, so the real git path is exercised. Fake secrets are
assembled at run time and never written literally in this file.
"""

import json
import os
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path

from app.review.engine import review_staged
from app.review.git import run_git
from app.review.paths import ONLY_IN_RIP
from eval.review.history import require_complete

_IDENTITY = ["-c", "user.name=planted", "-c", "user.email=planted@example.invalid"]
_PLAIN = ["-c", "core.autocrlf=false", "-c", "commit.gpgsign=false"]

# Built at run time so no credential-shaped literal appears in source.
SK = "sk-" + "aB3dE9" * 8
KEY_BODY = "a1B2" * 12
KEYS = {
    "aws": "AKIA" + "A1B2" * 4,
    "github": "ghp_" + KEY_BODY,
    "github-fine-grained": "github_pat_" + KEY_BODY,
    "sk": SK,
    "slack": "xoxb-" + KEY_BODY,
    "private-key": "-----BEGIN " + "PRIVATE KEY-----" + "\\n" + KEY_BODY,
    "jwt": "eyJ" + ".".join([KEY_BODY] * 3),
    "google": "AIza" + KEY_BODY[:35],
    "stripe": "sk_" + "live_" + KEY_BODY,
    "gitlab": "glpat-" + KEY_BODY,
}
PLAIN_VALUE = "Zq81vL" + "m20xKd93Tp"  # secret-like in an example, no known shape

_TEST = "backend/tests/test_sample.py"
_CODE = "backend/app/sample.py"
_JS_TEST = "frontend/src/sample.test.ts"
_JS_CODE = "frontend/src/sample.ts"


@dataclass(frozen=True)
class PlantedCase:
    name: str
    files: dict[str, str]
    expect: set[str]
    prior: dict[str, str] | None = None
    resembles: str = ""
    """For a ``-clean`` case: the check ID whose problem it looks like."""
    renames: tuple[tuple[str, str], ...] = ()
    """``(old, new)`` renames staged on top of ``prior``."""
    also_staged: dict[str, str] = field(default_factory=dict)
    """Files staged in the real index but left out of the temporary index."""
    pathspec: bool = False
    """Review through a ``GIT_INDEX_FILE`` temporary index holding only
    ``files``, as ``git commit <path>`` does."""


def _py(*lines: str) -> str:
    return "\n".join(lines) + "\n"


def _skip_case(name: str, line: str, *, path: str = _TEST) -> PlantedCase:
    body = _py("def test_x():", f"    {line}") if path.endswith(".py") else _py(line)
    return PlantedCase(name, {path: body}, {"RIP-T1"})


def _rule(files: str, cannot_import: str, *exceptions: str) -> str:
    return _py(
        "[[rule]]",
        'name = "planted"',
        f'files = ["{files}"]',
        f'cannot_import = ["{cannot_import}"]',
        f"except = {json.dumps(exceptions)}",
    )


_RULES = "rip-rules.toml"
_PY_RULE = ("shop/pages/**", "shop/store/orders.py")
_PY_PROJECT = {
    _RULES: _rule(*_PY_RULE),
    "shop/__init__.py": "",
    "shop/pages/home.py": _py("TITLE = 'Home'"),
    "shop/store/__init__.py": _py("from shop.store.orders import Order"),
    "shop/store/orders.py": _py("class Order:", "    total = 0"),
    "shop/store/prices.py": _py("def price():", "    return 1"),
}
_TS_RULE = ("web/pages/**", "web/store/orders.ts")
_TS_PROJECT = {
    _RULES: _rule(*_TS_RULE),
    "web/tsconfig.json": '{"compilerOptions": {"paths": {"@/*": ["./*"]}}}',
    "web/pages/Home.tsx": _py('export const title = "Home";'),
    "web/store/index.ts": _py('export { orders } from "./orders";'),
    "web/store/orders.ts": _py("export const orders = [];", "export const total = 0;"),
    "web/store/prices.ts": _py("export const price = 1;"),
}

_PY_USED = {
    "shop/__init__.py": "",
    "shop/prices.py": _py("def price():", "    return 1", "", "def tax():", "    return 2"),
    "shop/cart.py": _py("from shop.prices import price", "", "print(price())"),
}
_TS_USED = {
    "web/tsconfig.json": '{"compilerOptions": {"paths": {"@/*": ["./*"]}}}',
    "web/lib/prices.ts": _py("export const price = 1;", "export const tax = 2;"),
    "web/pages/Cart.tsx": _py('import { price } from "@/lib/prices";', "export const p = price;"),
}
_PY_TAX = _py("def tax():", "    return 2")
_TS_TAX = _py("export const tax = 2;")
_TS_OWN_EXPORTS = _py(
    "function list(exports: string[]) {",
    "  exports.length = 0;",
    "  return exports;",
    "}",
)

PLANTED: tuple[PlantedCase, ...] = (
    # --- S1: a test asserts a secret value
    PlantedCase("s1-credential-shape", {_TEST: _py(f'KEY = "{SK}"')}, {"RIP-S1"}),
    PlantedCase(
        "s1-clean", {_TEST: _py('KEY = "not-a-real-key"')}, set(), resembles="RIP-S1"
    ),
    PlantedCase(
        "owner-story-one-commit",
        {
            ".env.example": _py(f"API_TOKEN={PLAIN_VALUE}"),
            _TEST: _py(f'assert settings.token == "{PLAIN_VALUE}"'),
        },
        {"RIP-S1", "RIP-S2"},
    ),
    PlantedCase(
        "owner-story-two-commits",
        {_TEST: _py(f'assert settings.token == "{PLAIN_VALUE}"')},
        {"RIP-S1"},
        prior={".env.example": _py(f"API_TOKEN={PLAIN_VALUE}")},
    ),
    PlantedCase(
        "owner-story-two-commits-clean",
        {_TEST: _py('assert settings.token == "changeme"')},
        set(),
        prior={".env.example": _py("API_TOKEN=changeme")},
        resembles="RIP-S1",
    ),
    PlantedCase(
        "env-dist-one-commit",
        {
            ".env.dist": _py(f"DB_PASSWORD={PLAIN_VALUE}"),
            _TEST: _py(f'assert settings.password == "{PLAIN_VALUE}"'),
        },
        {"RIP-S1", "RIP-S2"},
    ),
    PlantedCase(
        "env-dist-two-commits",
        {_TEST: _py(f'assert settings.password == "{PLAIN_VALUE}"')},
        {"RIP-S1"},
        prior={".env.dist": _py(f"DB_PASSWORD={PLAIN_VALUE}")},
    ),
    # --- S2: an example file holds a real-looking value
    PlantedCase(
        "s2-real-value", {".env.example": _py(f"DB_PASSWORD={PLAIN_VALUE}")}, {"RIP-S2"}
    ),
    PlantedCase(
        "s2-commented-out",
        {".env.example": _py(f"# API_TOKEN={PLAIN_VALUE}")},
        {"RIP-S2"},
    ),
    PlantedCase(
        "s2-credential-shape", {".env.sample": _py(f"KEY_NOTE={SK}")}, {"RIP-S2"}
    ),
    PlantedCase(
        "s2-clean",
        {".env.example": _py("API_TOKEN=your-token-here", "DB_PASSWORD=<password>")},
        set(),
        resembles="RIP-S2",
    ),
    # --- S3: a secret file is staged
    PlantedCase("s3-env-staged", {".env": _py("SOME_FLAG=1")}, {"RIP-S3"}),
    PlantedCase(
        "s3-env-local-staged", {"config/.env.local": _py("SOME_FLAG=1")}, {"RIP-S3"}
    ),
    PlantedCase(
        "s3-renamed-env",
        {},
        {"RIP-S3"},
        prior={".env": _py("SOME_FLAG=1")},
        renames=((".env", "config.txt"),),
    ),
    PlantedCase(
        "s3-clean",
        {".env.example": _py("API_TOKEN=changeme"), "docs/environment.md": "notes\n"},
        set(),
        resembles="RIP-S3",
    ),
    # --- S4: a key of a known shape in an ordinary file
    *(
        PlantedCase(
            f"s4-{name}", {"config/app.yaml": _py("name: app", f"key: {key}")}, {"RIP-S4"}
        )
        for name, key in KEYS.items()
    ),
    PlantedCase("s4-code", {_CODE: _py(f'KEY = "{SK}"')}, {"RIP-S4"}),
    PlantedCase("s4-json", {"settings.json": _py(f'{{"key": "{SK}"}}')}, {"RIP-S4"}),
    PlantedCase("s4-generated", {"dist/app.min.js": _py(f'var k="{SK}"')}, {"RIP-S4"}),
    PlantedCase(
        "s4-long-line", {_JS_CODE: _py(f'const k = "{"x " * 700}{SK}";')}, {"RIP-S4"}
    ),
    PlantedCase(
        "s4-private-key-next-line",
        {"deploy/notes.txt": _py("-----BEGIN " + "PRIVATE KEY-----", KEY_BODY)},
        {"RIP-S4"},
    ),
    PlantedCase(
        "s4-clean",
        {
            "web/app.css": _py(".sk-folding-cube-container-large { margin: 0; }"),
            _CODE: _py('is_key = "-----BEGIN ' + 'PRIVATE KEY-----" in text'),
            "docs/setup.md": _py("Set the key: ghp_" + "example" + KEY_BODY),
        },
        set(),
        resembles="RIP-S4",
    ),
    # --- T1: a test is skipped or switched off
    _skip_case("t1-pytest-mark-skip", "@pytest.mark.skip(reason='later')"),
    _skip_case("t1-pytest-skip-call", "pytest.skip('later')"),
    _skip_case("t1-xfail", "@pytest.mark.xfail"),
    _skip_case("t1-unittest-skip", "@unittest.skip('later')"),
    _skip_case("t1-it-skip", "it.skip('works', () => {});", path=_JS_TEST),
    _skip_case("t1-it-todo", "it.todo('works');", path=_JS_TEST),
    _skip_case("t1-test-only", "test.only('works', () => {});", path=_JS_TEST),
    _skip_case("t1-xit", "xit('works', () => {});", path=_JS_TEST),
    PlantedCase(
        "t1-clean",
        {
            _TEST: _py(
                "@pytest.mark.skipif(sys.platform == 'win32', reason='posix only')",
                "def test_x():",
                "    assert run() == 1",
            )
        },
        set(),
        resembles="RIP-T1",
    ),
    PlantedCase(
        "t1-clean-unsupported-language",
        {"cmd/main_test.go": _py("func TestX(t *testing.T) {", "    t.Skip()", "}")},
        set(),
        resembles="RIP-T1",
    ),
    PlantedCase(
        "t1-clean-excluded-path",
        {"backend/eval/review/cases.py": _py("pytest.skip('planted')")},
        set(),
        prior=dict.fromkeys(ONLY_IN_RIP, ""),  # only RIP's own repository has this folder
        resembles="RIP-T1",
    ),
    # --- T2: assertions removed
    PlantedCase(
        "t2-assertions-removed",
        {_TEST: _py("def test_x():", "    value = run()")},
        {"RIP-T2"},
        prior={_TEST: _py("def test_x():", "    value = run()", "    assert value == 1")},
    ),
    PlantedCase(
        "t2-test-file-deleted",
        {_TEST: ""},
        {"RIP-T2"},
        prior={_TEST: _py("def test_x():", "    assert run() == 1")},
    ),
    PlantedCase(
        "t2-clean",
        {_TEST: _py("def test_x():", "    value = run()", "    assert other(value) == 2")},
        set(),
        prior={_TEST: _py("def test_x():", "    value = run()", "    assert value == 1")},
        resembles="RIP-T2",
    ),
    # --- T3: an assertion that cannot fail
    PlantedCase(
        "t3-assert-true", {_TEST: _py("def test_x():", "    assert True")}, {"RIP-T3"}
    ),
    PlantedCase(
        "t3-expect-true",
        {_JS_TEST: _py("it('works', () => {", "  expect(true).toBe(true);", "});")},
        {"RIP-T3"},
    ),
    PlantedCase(
        "t3-clean",
        {_TEST: _py("def test_x():", "    assert run() is True")},
        set(),
        resembles="RIP-T3",
    ),
    # --- T4: expected value changed with the code (informational)
    PlantedCase(
        "t4-expected-changed",
        {
            _CODE: _py("def total():", "    return 41"),
            _TEST: _py("def test_total():", "    assert total() == 41"),
        },
        {"RIP-T4"},
        prior={
            _CODE: _py("def total():", "    return 42"),
            _TEST: _py("def test_total():", "    assert total() == 42"),
        },
    ),
    PlantedCase(
        "t4-weaker-comparison",
        {
            _CODE: _py("def total():", "    return 41"),
            _TEST: _py("def test_total():", "    assert total() is not None"),
        },
        {"RIP-T4"},
        prior={
            _CODE: _py("def total():", "    return 42"),
            _TEST: _py("def test_total():", "    assert total() == 42"),
        },
    ),
    PlantedCase(
        "t4-clean",
        {_TEST: _py("def test_total():", "    assert total() == 41")},
        set(),
        prior={_TEST: _py("def test_total():", "    assert total() == 42")},
        resembles="RIP-T4",
    ),
    # --- E1: error check silenced without naming a rule
    PlantedCase("e1-noqa", {_CODE: _py("import os  # noqa")}, {"RIP-E1"}),
    PlantedCase("e1-noqa-no-space", {_CODE: _py("import os #noqa")}, {"RIP-E1"}),
    PlantedCase(
        "e1-type-ignore", {_CODE: _py("x: int = 'a'  # type: ignore")}, {"RIP-E1"}
    ),
    PlantedCase(
        "e1-type-ignore-no-space",
        {_CODE: _py("x: int = 'a'  #type:ignore")},
        {"RIP-E1"},
    ),
    PlantedCase(
        "e1-ts-ignore",
        {_JS_CODE: _py("// @ts-ignore", "const x: number = 'a';")},
        {"RIP-E1"},
    ),
    PlantedCase(
        "e1-eslint-disable",
        {_JS_CODE: _py("/* eslint-disable */", "const x = 1;")},
        {"RIP-E1"},
    ),
    PlantedCase(
        "e1-clean",
        {
            _CODE: _py(
                "import os  # noqa: F401",
                "x: int = 'a'  # type: ignore[assignment]",
            )
        },
        set(),
        resembles="RIP-E1",
    ),
    # --- E2: error swallowed broadly
    PlantedCase(
        "e2-except-exception-pass",
        {_CODE: _py("try:", "    run()", "except Exception:", "    pass")},
        {"RIP-E2"},
    ),
    PlantedCase(
        "e2-bare-except",
        {_CODE: _py("try:", "    run()", "except:", "    ...")},
        {"RIP-E2"},
    ),
    PlantedCase(
        "e2-empty-catch",
        {_JS_CODE: _py("try {", "  run();", "} catch (error) {", "}")},
        {"RIP-E2"},
    ),
    PlantedCase(
        "e2-clean",
        {
            _CODE: _py(
                "try:",
                "    run()",
                "except ValueError:",
                "    pass",
                "try:",
                "    run()",
                "except Exception:",
                "    log.exception('failed')",
            )
        },
        set(),
        resembles="RIP-E2",
    ),
    # --- B1: an import that a rule forbids, here through a file that passes it on
    PlantedCase(
        "b1-python",
        {"shop/pages/home.py": _py("from shop.store import Order")},
        {"RIP-B1"},
        prior=_PY_PROJECT,
    ),
    PlantedCase(
        "b1-typescript",
        {"web/pages/Home.tsx": _py('import { orders } from "@/store";')},
        {"RIP-B1"},
        prior=_TS_PROJECT,
    ),
    PlantedCase(
        "b1-python-moved",
        {},
        {"RIP-B1"},
        prior=_PY_PROJECT | {"shop/cart.py": _py("from shop.store.orders import Order")},
        renames=(("shop/cart.py", "shop/pages/cart.py"),),
    ),
    PlantedCase(
        "b1-typescript-moved",
        {},
        {"RIP-B1"},
        prior=_TS_PROJECT | {"web/cart.ts": _py('import { total } from "@/store/orders";')},
        renames=(("web/cart.ts", "web/pages/cart.ts"),),
    ),
    PlantedCase(
        "b1-python-clean",
        {
            "shop/pages/home.py": _py(
                "import json", "from shop.store.prices import price", "# from shop.store import Order"
            ),
            "shop/cart.py": _py("from shop.store.orders import Order"),
        },
        set(),
        prior=_PY_PROJECT,
        resembles="RIP-B1",
    ),
    PlantedCase(
        "b1-typescript-clean",
        {
            "web/pages/Home.tsx": _py(
                'import React from "react";',
                'import { price } from "@/store/prices";',
                "// import { orders } from '@/store';",
            ),
            "web/cart.ts": _py('import { orders } from "@/store/orders";'),
        },
        set(),
        prior=_TS_PROJECT,
        resembles="RIP-B1",
    ),
    # --- B2: a rule was loosened
    PlantedCase(
        "b2-python",
        {_RULES: _rule(*_PY_RULE, "shop/pages/home.py")},
        {"RIP-B2"},
        prior=_PY_PROJECT,
    ),
    PlantedCase(
        "b2-typescript",
        {_RULES: _rule(*_TS_RULE, "web/pages/Home.tsx")},
        {"RIP-B2"},
        prior=_TS_PROJECT,
    ),
    PlantedCase(
        "b2-python-clean",
        {_RULES: _py("# Pages show orders, they never load them.") + _rule(*_PY_RULE)},
        set(),
        prior=_PY_PROJECT,
        resembles="RIP-B2",
    ),
    PlantedCase(
        "b2-typescript-clean",
        {_RULES: _rule("web/pages/**", "web/store/**")},
        set(),
        prior=_TS_PROJECT,
        resembles="RIP-B2",
    ),
    # --- B3: a rule that no longer works, because its target was renamed
    PlantedCase(
        "b3-python",
        {"shop/store/__init__.py": ""},
        {"RIP-B3"},
        prior=_PY_PROJECT,
        renames=(("shop/store/orders.py", "shop/store/sales.py"),),
    ),
    PlantedCase(
        "b3-typescript",
        {"web/store/index.ts": _py('export { orders } from "./sales";')},
        {"RIP-B3"},
        prior=_TS_PROJECT,
        renames=(("web/store/orders.ts", "web/store/sales.ts"),),
    ),
    PlantedCase(
        "b3-python-clean",
        {
            "shop/store/__init__.py": _py("from shop.store.sales import Order"),
            _RULES: _rule("shop/pages/**", "shop/store/sales.py"),
        },
        set(),
        prior=_PY_PROJECT,
        renames=(("shop/store/orders.py", "shop/store/sales.py"),),
        resembles="RIP-B3",
    ),
    PlantedCase(
        "b3-typescript-clean",
        {
            "web/store/index.ts": _py('export { orders } from "./sales";'),
            _RULES: _rule("web/pages/**", "web/store/sales.ts"),
        },
        set(),
        prior=_TS_PROJECT,
        renames=(("web/store/orders.ts", "web/store/sales.ts"),),
        resembles="RIP-B3",
    ),
    # --- G1: the commit removes what another file still imports
    PlantedCase("g1-python", {"shop/prices.py": _PY_TAX}, {"RIP-G1"}, prior=_PY_USED),
    PlantedCase("g1-typescript", {"web/lib/prices.ts": _TS_TAX}, {"RIP-G1"}, prior=_TS_USED),
    PlantedCase("g1-python-deleted", {"shop/prices.py": ""}, {"RIP-G1"}, prior=_PY_USED),
    PlantedCase("g1-typescript-deleted", {"web/lib/prices.ts": ""}, {"RIP-G1"}, prior=_TS_USED),
    PlantedCase(
        "g1-python-moved",
        {},
        {"RIP-G1"},
        prior=_PY_USED,
        renames=(("shop/prices.py", "shop/costs.py"),),
    ),
    PlantedCase(
        "g1-typescript-moved",
        {},
        {"RIP-G1"},
        prior=_TS_USED,
        renames=(("web/lib/prices.ts", "web/lib/costs.ts"),),
    ),
    PlantedCase(
        "g1-python-reexport",
        {"shop/__init__.py": _py("from shop.prices import tax")},
        {"RIP-G1"},
        prior=_PY_USED
        | {
            "shop/__init__.py": _py("from shop.prices import price, tax"),
            "shop/cart.py": _py("from shop import price"),
        },
    ),
    PlantedCase(
        "g1-typescript-reexport",
        {"web/lib/index.ts": _py('export { tax } from "./prices";')},
        {"RIP-G1"},
        prior=_TS_USED
        | {
            "web/lib/index.ts": _py('export { price, tax } from "./prices";'),
            "web/pages/Cart.tsx": _py('import { price } from "@/lib";'),
        },
    ),
    PlantedCase(
        "g1-typescript-default",
        {"web/lib/prices.ts": _TS_TAX},
        {"RIP-G1"},
        prior=_TS_USED
        | {
            "web/lib/prices.ts": _py("export default function price() {}"),
            "web/pages/Cart.tsx": _py('import cost from "../lib/prices";'),
        },
    ),
    PlantedCase(
        "g1-python-clean",
        {
            "shop/prices.py": _py("from shop.costs import price") + _PY_TAX,
            "shop/costs.py": _py("def price():", "    return 1"),
        },
        set(),
        prior=_PY_USED,
        resembles="RIP-G1",
    ),
    PlantedCase(
        "g1-typescript-clean",
        {
            "web/lib/prices.ts": _TS_TAX,
            "web/pages/Cart.tsx": _py('import { tax } from "@/lib/prices";', "const price = tax;"),
        },
        set(),
        prior=_TS_USED,
        resembles="RIP-G1",
    ),
    PlantedCase(
        "g1-python-same-name-clean",
        {"shop/prices.py": _PY_TAX},
        set(),
        prior=_PY_USED
        | {
            "shop/costs.py": _py("def price():", "    return 1"),
            "shop/cart.py": _py("from shop.costs import price", "from shop.prices import tax"),
        },
        resembles="RIP-G1",
    ),
    PlantedCase(
        "g1-python-folder-clean",
        {"shop/fees.py": _PY_TAX},
        set(),
        prior=_PY_USED
        | {"shop/cart.py": _py("from shop import prices", "", "print(prices)")},
        renames=(("shop/prices.py", "shop/prices/costs.py"),),
        resembles="RIP-G1",
    ),
    PlantedCase(
        "g1-python-folder-name",
        {"shop/fees.py": _PY_TAX},
        {"RIP-G1"},
        prior=_PY_USED,
        renames=(("shop/prices.py", "shop/prices/costs.py"),),
    ),
    PlantedCase(
        "g1-python-rebound-clean",
        {"shop/prices.py": _PY_TAX},
        set(),
        prior=_PY_USED
        | {
            "shop/cart.py": _py(
                "from shop import prices", "", "prices = prices.tax()", "prices.price()"
            )
        },
        resembles="RIP-G1",
    ),
    PlantedCase(
        "g1-python-module-use",
        {"shop/prices.py": _PY_TAX},
        {"RIP-G1"},
        prior=_PY_USED | {"shop/cart.py": _py("from shop import prices", "", "prices.price()")},
    ),
    PlantedCase(
        "g1-python-run-time-name-clean",
        {"shop/prices.py": _PY_TAX + _py("globals()['price'] = tax")},
        set(),
        prior=_PY_USED,
        resembles="RIP-G1",
    ),
    PlantedCase(
        "g1-python-own-dictionary",
        {"shop/prices.py": _PY_TAX + _py("names = {}", "names['price'] = tax")},
        {"RIP-G1"},
        prior=_PY_USED,
    ),
    PlantedCase(
        "g1-typescript-module-exports-clean",
        {"web/lib/prices.ts": _TS_TAX + _py("module.exports = { price: tax };")},
        set(),
        prior=_TS_USED,
        resembles="RIP-G1",
    ),
    PlantedCase(
        "g1-typescript-page-exports",
        {"web/lib/prices.ts": _TS_TAX + _py("page.exports = { price: tax };")},
        {"RIP-G1"},
        prior=_TS_USED,
    ),
    PlantedCase(
        "g1-python-no-diff",
        {"shop/prices.py": _PY_TAX},
        {"RIP-G1"},
        prior=_PY_USED | {".gitattributes": _py("*.py -diff")},
    ),
    PlantedCase(
        "g1-typescript-broken-config-clean",
        {"web/lib/prices.ts": _TS_TAX},
        set(),
        prior=_TS_USED | {"web/tsconfig.json": "{ broken"},
        resembles="RIP-G1",
    ),
    PlantedCase(
        "g1-python-long-blank-line",
        {"shop/prices.py": _PY_TAX},
        {"RIP-G1"},
        prior=_PY_USED
        | {"shop/prices.py": _py("def price():", "    return 1", " " * 60_000 + "# x") + _PY_TAX},
    ),
    PlantedCase(
        "g1-python-star",
        {"shop/prices.py": _PY_TAX},
        {"RIP-G1"},
        prior=_PY_USED | {"shop/cart.py": _py("from shop.prices import *", "", "print(price())")},
    ),
    PlantedCase(
        "g1-python-star-other-clean",
        {"shop/prices.py": _PY_TAX},
        set(),
        prior=_PY_USED | {"shop/cart.py": _py("from shop.prices import *", "", "print(tax())")},
        resembles="RIP-G1",
    ),
    PlantedCase(
        "g1-python-import-list",
        {"shop/__init__.py": _py("from shop.prices import (", "    tax,", ")")},
        {"RIP-G1"},
        prior=_PY_USED
        | {
            "shop/__init__.py": _py("from shop.prices import (", "    price, tax,", ")"),
            "shop/cart.py": _py("from shop import price"),
        },
    ),
    PlantedCase(
        "g1-typescript-export-list",
        {"web/lib/index.ts": _py("export {", "  tax,", '} from "./prices";')},
        {"RIP-G1"},
        prior=_TS_USED
        | {
            "web/lib/index.ts": _py("export {", "  price, tax,", '} from "./prices";'),
            "web/pages/Cart.tsx": _py('import { price } from "@/lib";'),
        },
    ),
    PlantedCase(
        "g1-python-folder-use",
        {},
        {"RIP-G1"},
        prior=_PY_USED
        | {"shop/cart.py": _py("from shop import prices", "", "prices.price()")},
        renames=(("shop/prices.py", "shop/prices/costs.py"),),
    ),
    PlantedCase(
        "g1-python-folder-alias",
        {},
        {"RIP-G1"},
        prior=_PY_USED
        | {"shop/cart.py": _py("import shop.prices as p", "", "p.price()")},
        renames=(("shop/prices.py", "shop/prices/costs.py"),),
    ),
    PlantedCase(
        "g1-typescript-own-exports",
        {"web/lib/prices.ts": _TS_OWN_EXPORTS + _TS_TAX},
        {"RIP-G1"},
        prior=_TS_USED,
    ),
    PlantedCase(
        "g1-python-other-made-name",
        {"shop/prices.py": _PY_TAX + _py("globals()['_cache'] = 1")},
        {"RIP-G1"},
        prior=_PY_USED,
    ),
    PlantedCase(
        "g1-typescript-umd-clean",
        {
            "web/lib/prices.ts": _py(
                "(function (global, factory) {",
                "  typeof exports === 'object' ? factory(exports) : factory(global.lib = {});",
                "})(this, function (exports) {",
                "  exports.price = 1;",
                "});",
            )
        },
        set(),
        prior=_TS_USED,
        resembles="RIP-G1",
    ),
    PlantedCase(
        "g1-python-file-between-clean",
        {"shop/prices.py": _PY_TAX},
        set(),
        prior=_PY_USED
        | {
            "shop/front.py": _py("from shop.prices import *", "", "def __getattr__(name):", "    ..."),
            "shop/cart.py": _py("from shop.front import price"),
        },
        resembles="RIP-G1",
    ),
    PlantedCase(
        "g1-python-file-between",
        {"shop/prices.py": _PY_TAX},
        {"RIP-G1"},
        prior=_PY_USED
        | {
            "shop/front.py": _py("from shop.prices import *"),
            "shop/cart.py": _py("from shop.front import price"),
        },
    ),
    # --- git behaviour
    PlantedCase(
        "pathspec-commit",
        {_TEST: _py(f'KEY = "{SK}"')},
        {"RIP-S1"},
        pathspec=True,
        also_staged={
            "backend/tests/test_other.py": _py("def test_y():", "    pytest.skip('x')")
        },
    ),
    # --- acceptance notes
    PlantedCase(
        "note-matching-id",
        {
            _TEST: _py(
                "# rip: accepted RIP-T1 — flaky on Windows, issue 42", "pytest.skip('x')"
            )
        },
        {"RIP-T1"},
    ),
    PlantedCase(
        "note-mismatched-id",
        {
            _TEST: _py(
                "# rip: accepted RIP-E1 — flaky on Windows, issue 42", "pytest.skip('x')"
            )
        },
        {"RIP-T1", "RIP-NOTE"},
    ),
    PlantedCase(
        "note-without-reason",
        {_TEST: _py("# rip: accepted RIP-T1", "pytest.skip('x')")},
        {"RIP-T1", "RIP-NOTE"},
    ),
)


@dataclass(frozen=True)
class CaseOutcome:
    name: str
    expected: frozenset[str]
    found: frozenset[str]

    @property
    def passed(self) -> bool:
        return self.expected == self.found


@dataclass(frozen=True)
class PlantedResult:
    cases: int
    outcomes: tuple[CaseOutcome, ...]
    recall: float
    """Expected (case, check) pairs that fired, over all expected pairs."""
    failures: tuple[str, ...]
    """Cases whose findings differ from ``expect`` in either direction."""
    clean_cases: int
    clean_false_alarms: int


def _write(root: Path, files: dict[str, str]) -> None:
    for relative, text in files.items():
        target = root / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(text.encode("utf-8"))


def _git(root: Path, args: list[str]) -> str:
    return run_git(root, [*_IDENTITY, *_PLAIN, *args])


@contextmanager
def _index_file(path: Path) -> Iterator[None]:
    previous = os.environ.get("GIT_INDEX_FILE")
    os.environ["GIT_INDEX_FILE"] = str(path)
    try:
        yield
    finally:
        if previous is None:
            os.environ.pop("GIT_INDEX_FILE", None)
        else:
            os.environ["GIT_INDEX_FILE"] = previous


def _found_ids(case: PlantedCase) -> frozenset[str]:
    with tempfile.TemporaryDirectory(prefix="rip-planted-") as scratch:
        root = Path(scratch) / "repo"
        root.mkdir()
        _git(root, ["init", "-q"])
        if case.prior:
            _write(root, case.prior)
            _git(root, ["add", "-A"])
            _git(root, ["commit", "-q", "-m", "prior"])
        else:
            _git(root, ["commit", "-q", "--allow-empty", "-m", "prior"])

        for old, new in case.renames:
            (root / new).parent.mkdir(parents=True, exist_ok=True)
            _git(root, ["mv", old, new])

        if case.pathspec:
            _write(root, case.also_staged)
            _git(root, ["add", "-A"])
            with _index_file(Path(scratch) / "temporary-index"):
                _git(root, ["read-tree", "HEAD"])
                _write(root, case.files)
                _git(root, ["add", "-A", "--", *case.files])
                report = review_staged(root, block=False, accept_reviewed=False)
        else:
            _write(root, case.files)
            for relative, text in case.files.items():
                # An empty file stands for a deletion of a committed file.
                if text == "" and case.prior and relative in case.prior:
                    (root / relative).unlink()
            _git(root, ["add", "-A"])
            report = review_staged(root, block=False, accept_reviewed=False)

    return frozenset(item.finding.check_id for item in require_complete(report).findings)


def run_planted(cases: tuple[PlantedCase, ...] = PLANTED) -> PlantedResult:
    outcomes = tuple(
        CaseOutcome(case.name, frozenset(case.expect), _found_ids(case))
        for case in cases
    )
    expected_pairs = sum(len(o.expected) for o in outcomes)
    hit_pairs = sum(len(o.expected & o.found) for o in outcomes)
    clean = [o for o in outcomes if not o.expected]
    return PlantedResult(
        cases=len(outcomes),
        outcomes=outcomes,
        recall=hit_pairs / expected_pairs if expected_pairs else 1.0,
        failures=tuple(o.name for o in outcomes if not o.passed),
        clean_cases=len(clean),
        clean_false_alarms=sum(1 for o in clean if o.found),
    )
