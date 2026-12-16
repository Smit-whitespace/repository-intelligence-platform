"""Masking of the forms in which a value is given to a secret-like name.

Each test shows a line the model must never see the value of, in a file of
the kind where that form is usual.
"""

import time

import pytest

from app.review.diff import DiffLine
from app.review.opinion.masking import mask_hunk

SECRET = "Zq8" + "rT5vXw" * 4  # 27 characters, nothing placeholder-like


def _mask(path: str, *texts: str) -> list[str]:
    hunk = [DiffLine("added", number, text) for number, text in enumerate(texts, 1)]
    return [line.text for line in mask_hunk(path, hunk)]


def _joined(path: str, *texts: str) -> str:
    return "\n".join(_mask(path, *texts))


@pytest.mark.parametrize(
    ("path", "line"),
    [
        ("docker-compose.yml", f"      - POSTGRES_PASSWORD={SECRET}"),
        ("docker-compose.yml", f"      - 'POSTGRES_PASSWORD={SECRET}'"),
        ("compose.env", f"POSTGRES_PASSWORD={SECRET}"),
        ("run.sh", f"POSTGRES_PASSWORD={SECRET}"),
        ("app.py", f"POSTGRES_PASSWORD={SECRET}"),
        ("main.go", f"POSTGRES_PASSWORD={SECRET}"),
    ],
)
def test_a_compose_item_or_a_bare_assignment_is_masked(path: str, line: str) -> None:
    assert SECRET not in _joined(path, line)


def test_a_compose_item_keeps_its_name_and_a_placeholder() -> None:
    out = _joined(
        "docker-compose.yml",
        "      - POSTGRES_PASSWORD=changeme",
        "      - POSTGRES_USER=admin",
        f"      - POSTGRES_PASSWORD={SECRET}",
    )

    assert "POSTGRES_PASSWORD=changeme" in out
    assert "POSTGRES_USER=admin" in out
    assert "POSTGRES_PASSWORD=" in out


@pytest.mark.parametrize(
    "line",
    [
        f"ENV API_KEY={SECRET}",
        f"ENV API_KEY {SECRET}",
        f"ARG DB_PASSWORD {SECRET}",
        f"env api_key={SECRET}",
    ],
)
def test_a_dockerfile_env_line_is_masked(line: str) -> None:
    out = _joined("Dockerfile", line)

    assert SECRET not in out
    assert out.startswith(line.split()[0])


def test_a_dockerfile_env_line_for_another_name_is_left_alone() -> None:
    assert _mask("Dockerfile", "ENV APP_HOME /srv/app") == ["ENV APP_HOME /srv/app"]


@pytest.mark.parametrize(
    "line",
    [
        f'curl -H "X-Api-Key: {SECRET}" https://example.org',
        f"curl -H 'X-Api-Key: {SECRET}' https://example.org",
        f'curl -H "Authorization: {SECRET}" https://example.org',
        f'curl -H "Authorization: Token {SECRET}" https://example.org',
        f'env = "DB_PASSWORD={SECRET}"',
        f'curl -H "Proxy-Authorization: Basic {SECRET}"',
    ],
)
def test_a_header_written_inside_one_string_is_masked(line: str) -> None:
    assert SECRET not in _joined("deploy.sh", line)
    assert SECRET not in _joined("app.py", line)


def test_a_header_string_keeps_what_is_not_a_secret() -> None:
    lines = [
        'curl -H "Content-Type: application/json"',
        'log("password: %s")',
        'log("token: {token}")',
        'log("Authorization: ${AUTH_HEADER}")',
        'x = "Authorization: "',
    ]

    assert _mask("deploy.sh", *lines)[0] == lines[0]
    assert _mask("app.py", *lines)[2:] == lines[2:]


def test_a_value_on_the_line_after_an_opening_bracket_is_masked() -> None:
    out = _mask(
        "settings.py",
        "SECRET_KEY = (",
        f'    "{SECRET}"',
        ")",
        "DEBUG = False",
    )

    assert SECRET not in "\n".join(out)
    assert out[0] == "SECRET_KEY = ("
    assert out[2:] == [")", "DEBUG = False"]


@pytest.mark.parametrize("opener", ["API_TOKEN=(", "api_token = [", "export TOKEN=\\"])
def test_other_openers_carry_to_the_next_line(opener: str) -> None:
    out = _mask("settings.py", opener, f"    '{SECRET}',", "    )")

    assert SECRET not in "\n".join(out)
    assert out[0] == opener


def test_a_unquoted_value_after_a_continuation_is_masked() -> None:
    assert SECRET not in _joined("deploy.sh", "export API_TOKEN=\\", f"  {SECRET}")


def test_the_value_of_a_name_that_is_not_secret_like_is_not_carried() -> None:
    out = _mask("settings.py", "NAMES = (", f'    "{SECRET}"', ")")

    assert SECRET in "\n".join(out)


def test_the_carry_stops_at_the_closing_bracket() -> None:
    out = _mask(
        "settings.py", "TOKEN = (", f'    "{SECRET}"', ")", f'OTHER = "{SECRET}x"'
    )

    assert out[3] == f'OTHER = "{SECRET}x"'


@pytest.mark.parametrize("marker", ["|", ">", "|-", ">+", "|2"])
def test_the_lines_of_a_yaml_block_scalar_are_masked(marker: str) -> None:
    out = _mask(
        "config.yaml",
        "service:",
        f"  password: {marker}",
        f"    {SECRET}",
        f"    {SECRET}more",
        "  user: admin",
    )

    joined = "\n".join(out)
    assert SECRET not in joined
    assert out[1] == f"  password: {marker}"
    assert out[4] == "  user: admin"


def test_a_block_scalar_stops_at_the_next_key_of_the_same_depth() -> None:
    out = _mask(
        "config.yaml",
        "- password: >",
        f"    {SECRET}",
        "  host: db.internal",
    )

    assert SECRET not in "\n".join(out)
    assert out[2] == "  host: db.internal"


def test_the_carry_does_not_cross_from_added_to_removed_lines() -> None:
    hunk = [
        DiffLine("removed", 1, "TOKEN = ("),
        DiffLine("added", 1, "TOKEN = get_token()"),
        DiffLine("added", 2, f'NAME = "{SECRET}x"'),
        DiffLine("context", 2, ")"),
    ]

    out = [line.text for line in mask_hunk("settings.py", hunk)]

    assert out[2] == f'NAME = "{SECRET}x"'


LONG_SECRET = "0123456789abcdef" * 4


def test_a_value_wrapped_onto_the_line_after_a_bare_assignment_is_masked() -> None:
    out = _mask("auth.ts", "export const JWT_SECRET =", f'  "{LONG_SECRET}";')

    assert LONG_SECRET not in "\n".join(out)
    assert out[0] == "export const JWT_SECRET ="


def test_a_yaml_value_on_the_next_more_indented_line_is_masked() -> None:
    out = _mask("config.yml", "password:", "  hunter2-correct-horse-battery")

    assert "hunter2-correct-horse-battery" not in "\n".join(out)
    assert out[0] == "password:"


def test_a_bare_name_that_is_not_secret_like_carries_nothing() -> None:
    lines = ["export const GREETING =", '  "hello there, friend";']

    assert _mask("a.ts", *lines) == lines


def test_a_bare_assignment_carries_only_one_line() -> None:
    out = _mask(
        "a.ts",
        "export const API_KEY =",
        '  "a1b2c3d4e5f6a7b8c9d0";',
        'const label = "keep-this-visible";',
    )

    assert "a1b2c3d4e5f6a7b8c9d0" not in "\n".join(out)
    assert out[2] == 'const label = "keep-this-visible";'


def test_a_yaml_line_that_is_not_more_indented_is_not_carried() -> None:
    out = _mask("config.yml", "password:", "other: visible-value")

    assert out[1] == "other: visible-value"


def test_a_wrapped_value_on_removed_lines_is_masked() -> None:
    hunk = [
        DiffLine("removed", 1, "export const JWT_SECRET ="),
        DiffLine("removed", 2, f'  "{LONG_SECRET}";'),
    ]

    out = "\n".join(line.text for line in mask_hunk("auth.ts", hunk))

    assert LONG_SECRET not in out


@pytest.mark.parametrize(
    "lines",
    [
        ("credentials:", "  password: |", f"    {SECRET}"),
        ("secrets:", "  api_key: >", f"    {SECRET}"),
        ("export AWS_SESSION_TOKEN=", "SECRET_ARGS=(", f'  "--token" "{SECRET}"', ")"),
        ("credentials:", "  password:", f"    {SECRET}"),
    ],
)
def test_a_carried_line_is_judged_as_an_opener_too(lines: tuple[str, ...]) -> None:
    path = "run.sh" if lines[0].startswith("export") else "config.yml"

    assert SECRET not in _joined(path, *lines)


PLAIN = "hunter2-correct-horse-battery"


@pytest.mark.parametrize(
    "lines",
    [
        ("credentials:", "  password: |", f"    {PLAIN}"),
        ("secrets:", "  password:", f"    {PLAIN}"),
    ],
)
def test_the_value_lines_of_a_carried_opener_are_masked(lines: tuple[str, ...]) -> None:
    # The value is plain words, so only the carry can hide it.
    assert PLAIN not in _joined("config.yml", *lines)


def test_a_carried_bare_assignment_carries_the_line_after_it() -> None:
    # ``SECRET =`` is carried as the value of ``TOKEN =``, and is itself a
    # bare name whose value is the next line. Only the quotes show it.
    out = _joined("a.ts", "const TOKEN =", "  SECRET =", f'    "{PLAIN}";')

    assert PLAIN not in out


@pytest.mark.parametrize(
    "value",
    [
        f"p={PLAIN}",
        f"{PLAIN}= # rotated",
        f"host=db user=app password={PLAIN} dbname=main",
        f"Server=db;Database=main;User Id=app;Password={PLAIN};",
        f"AccountName=store;AccountKey={PLAIN}==",
    ],
)
def test_a_yaml_value_with_an_equals_sign_in_it_is_still_the_value(value: str) -> None:
    for key in ("password:", "db_password:", "credentials:", "access_key:"):
        assert PLAIN not in _joined("config.yml", key, f"  {value}"), key


@pytest.mark.parametrize(
    ("path", "lines"),
    [
        (".env.example", ["SECRET_KEY=", "DATABASE_URL="]),
        ("release.sh", ["export GITHUB_TOKEN=", "gh release create v1.0.0"]),
        ("Dockerfile", ["ARG NPM_TOKEN=", "RUN npm ci"]),
        ("settings.ini", ["password =", "user = admin"]),
        ("ci.yml", ["secrets:", "  name: app-secrets"]),
        ("pod.yml", ["secretKeyRef:", "  name: app-secrets"]),
        ("ci.yml", ["secrets:", "  - db_password"]),
    ],
)
def test_a_bare_name_does_not_swallow_an_entry_on_the_next_line(
    path: str, lines: list[str]
) -> None:
    assert _mask(path, *lines)[1] == lines[1]


def test_a_secret_like_parent_key_leaves_the_next_line_to_the_usual_rules() -> None:
    line = "  NPM_TOKEN: ${{ secrets.NPM_TOKEN }}"
    alone = _mask("ci.yml", line)[0]

    assert _mask("ci.yml", "secrets:", line)[1] == alone


@pytest.mark.parametrize("placeholder", ['"${JWT_SECRET}";', '"changeme";'])
def test_a_placeholder_on_the_next_line_is_left_alone(placeholder: str) -> None:
    lines = ["export const JWT_SECRET =", f"  {placeholder}"]

    assert _mask("auth.ts", *lines) == lines


@pytest.mark.parametrize(
    "line",
    [
        f'DATABASE_URL = "postgres://admin:{SECRET}@db.example.com/prod"',
        f"postgres://admin:{SECRET}@db.example.com/prod",
        f"redis://:{SECRET}@cache:6379/0",
        f"- DSN=mysql+pymysql://root:{SECRET}@10.0.0.5:3306/app",
        f"git remote add origin https://bot:{SECRET}@github.com/x/y.git",
    ],
)
def test_the_password_in_a_url_is_masked_in_any_file(line: str) -> None:
    for path in ("settings.py", "docker-compose.yml", "notes.txt", "main.go", "run.sh"):
        out = _joined(path, line)
        assert SECRET not in out
        assert "@" in out


def test_a_url_keeps_its_user_host_and_a_placeholder_password() -> None:
    out = _joined(
        "settings.py",
        f'A = "postgres://admin:{SECRET}@db.example.com/prod"',
        'B = "postgres://admin:changeme@localhost/dev"',
        'C = "https://example.org/a:b@c"',
    ).splitlines()

    assert out[0].startswith('A = "postgres://admin:') and "@db.example.com/prod" in out[0]
    assert out[1] == 'B = "postgres://admin:changeme@localhost/dev"'
    assert out[2] == 'C = "https://example.org/a:b@c"'


def test_a_password_with_an_at_sign_is_masked_up_to_the_last_one() -> None:
    out = _joined("a.py", f"u = 'postgres://a:{SECRET}@x{SECRET}@host/db'")

    assert SECRET not in out
    assert "@host/db" in out


def test_the_existing_forms_are_still_masked() -> None:
    out = _joined(
        "a.py",
        f'API_KEY = "{SECRET}1"',
        f'os.Setenv("API_KEY", "{SECRET}2")',
        f'h = "Bearer {SECRET}3"',
    )

    for n in range(1, 4):
        assert f"{SECRET}{n}" not in out


# --- linear time --------------------------------------------------------------

_SIZE = 100_000


def _assert_linear(shape: str, bound: float) -> None:
    for path in ("a.py", "a.go", ".env.example", "docker-compose.yml"):
        started = time.perf_counter()
        mask_hunk(path, [DiffLine("added", 1, shape)])
        assert time.perf_counter() - started < bound, (path, shape[:20])


def test_the_new_forms_are_linear_on_very_long_lines() -> None:
    shapes = [
        "- POSTGRES_PASSWORD=" * (_SIZE // 20),
        "ENV API_KEY " * (_SIZE // 12),
        '"X-Api-Key: ' * (_SIZE // 12),
        '"Authorization: ' * (_SIZE // 16),
        "postgres://u:" * (_SIZE // 13),
        "://" + "a" * 150 + ":" + "b" * 400 + " ",
        "://" * (_SIZE // 3),
        "a" * _SIZE + "://",
        "TOKEN = (" + " " * _SIZE,
        "password: |" + " " * _SIZE,
    ]
    for shape in shapes:
        _assert_linear(shape, 1.5)


def test_a_long_run_of_bare_assignments_is_masked_in_linear_time() -> None:
    count = _SIZE // 20
    lines = []
    for i in range(count):
        lines += ["TOKEN =", f'  "v{i:017d}";']
    hunk = [DiffLine("added", n, text) for n, text in enumerate(lines, 1)]

    started = time.perf_counter()
    out = mask_hunk("a.ts", hunk)

    assert time.perf_counter() - started < 1.5 * (count * 2 * 12) / _SIZE
    assert "v00000000000000001" not in out[3].text


def test_a_long_gap_around_a_bare_operator_is_masked_in_linear_time() -> None:
    line = "token:" + " " * 60 + "=" + " " * 230 + "x"
    assert len(line) <= 300
    count = _SIZE // len(line)
    hunk = [DiffLine("added", n, line) for n in range(1, count + 1)]

    started = time.perf_counter()
    mask_hunk("a.ts", hunk)

    assert time.perf_counter() - started < 1.5 * (count * len(line)) / _SIZE


def test_many_long_bearer_and_basic_tokens_in_one_string_are_masked_in_linear_time() -> None:
    count = _SIZE * 5 // 26
    shape = '"' + ("Bearer abcdefghijklmnopq " * (count // 2)) + ("Basic abcdefghijklmnopq " * (count // 2)) + '"'

    started = time.perf_counter()
    out = mask_hunk("a.py", [DiffLine("added", 1, shape)])

    assert time.perf_counter() - started < 1.5 * len(shape) / _SIZE
    assert "abcdefghijklmnopq" not in out[0].text


def test_many_password_pairs_in_a_half_million_character_line_are_masked_in_linear_time() -> None:
    shape = "".join(f'password="v{i:017d}", ' for i in range(500_000 // 29))

    started = time.perf_counter()
    out = mask_hunk("a.py", [DiffLine("added", 1, shape)])

    assert time.perf_counter() - started < 1.5 * len(shape) / _SIZE
    assert "v00000000000000001" not in out[0].text


def test_many_distinct_credential_tokens_are_masked_in_linear_time() -> None:
    shape = " ".join(f"sk-{i:024d}" for i in range(500_000 // 28))

    started = time.perf_counter()
    out = mask_hunk("a.py", [DiffLine("added", 1, shape)])

    assert time.perf_counter() - started < 1.5 * len(shape) / _SIZE
    assert "sk-000000000000000000000001" not in out[0].text
