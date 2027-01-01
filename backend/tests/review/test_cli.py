import os
import subprocess
import sys
from pathlib import Path

import pytest

from app.cli import main


BACKEND = Path(__file__).resolve().parents[2]


def run_cli(
    cwd: Path, *args: str, env: dict[str, str] | None = None
) -> subprocess.CompletedProcess[bytes]:
    base = {**os.environ, "PYTHONPATH": str(BACKEND), **(env or {})}
    if env is None or "RIP_ACCEPT_REVIEWED" not in env:
        base.pop("RIP_ACCEPT_REVIEWED", None)
    env = base
    env.pop("PYTHONIOENCODING", None)
    env.pop("PYTHONUTF8", None)
    return subprocess.run(
        [sys.executable, "-m", "app.cli", *args],
        cwd=cwd,
        env=env,
        capture_output=True,
        check=False,
    )


def test_cli_imports_only_review() -> None:
    code = (
        "import app.cli, sys; "
        "print(any(m.startswith(('chromadb','fastapi','ollama')) for m in sys.modules))"
    )
    result = subprocess.run(
        [sys.executable, "-c", code],
        cwd=BACKEND,
        capture_output=True,
        text=True,
        check=True,
    )
    assert result.stdout.strip() == "False"


def test_cli_from_subdirectory(repo: Path, stage) -> None:  # type: ignore[no-untyped-def]
    stage({"sub/.env": "TOKEN=abcdefghijklmnopqrstuvwxyz\n"})

    result = run_cli(repo / "sub", "review", "--staged")

    out = result.stdout.decode("utf-8")
    assert "sub/.env" in out
    assert "../" not in out


def test_cli_exit_codes(repo: Path, stage, tmp_path: Path) -> None:  # type: ignore[no-untyped-def]
    stage({"a.py": "x = 1\n"})
    assert run_cli(repo, "review", "--staged").returncode == 0

    stage({".env": "TOKEN=abcdefghijklmnopqrstuvwxyz\n"})
    blocked = run_cli(repo, "review", "--staged")
    assert blocked.returncode == 1
    assert b"abcdefghijklmnopqrstuvwxyz" not in blocked.stdout

    outside = tmp_path / "outside"
    outside.mkdir()
    failed = run_cli(outside, "review", "--staged")
    assert failed.returncode == 2
    assert "not a git repository" in failed.stderr.decode("utf-8")


def test_cli_output_is_utf8_without_io_encoding(repo: Path, stage) -> None:  # type: ignore[no-untyped-def]
    stage({"a.py": "x = 1\n"})

    # The "Not checked" line names unsupported languages with a dash.
    stage({"main.go": "package main\n"})
    result = run_cli(repo, "review", "--staged")
    assert "—" in result.stdout.decode("utf-8")


def test_help_documents_acceptance_notes(capsys) -> None:  # type: ignore[no-untyped-def]
    with pytest.raises(SystemExit) as stop:
        main(["review", "--help"])

    assert stop.value.code == 0
    help_text = capsys.readouterr().out
    assert "rip: accepted RIP-XN" in help_text
    assert "three words" in help_text


def test_main_returns_exit_code(repo: Path, stage, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    stage({"a.py": "x = 1\n"})
    monkeypatch.chdir(repo)

    assert main(["review", "--staged"]) == 0


def test_main_requires_an_action(repo: Path, monkeypatch, capsys) -> None:  # type: ignore[no-untyped-def]
    monkeypatch.chdir(repo)

    with pytest.raises(SystemExit) as stop:
        main(["review"])

    assert stop.value.code == 2


NOTE = "rip: " + "accepted"
SELF_ACCEPTED_SKIP = (
    f'// {NOTE} RIP-T1 — flaky on Windows runner\nit.skip("works", () => {{}});\n'
)


def test_main_uncaught_exception_returns_2(
    repo: Path, stage, monkeypatch, capsys  # type: ignore[no-untyped-def]
) -> None:
    from app.review import engine

    stage({"a.py": "x = 1\n"})
    monkeypatch.chdir(repo)
    leaked = "content-" + "that-must-not-print"

    def explode(*args: object, **kwargs: object) -> None:
        raise IndexError(leaked)

    monkeypatch.setattr(engine, "review_staged", explode)

    assert main(["review", "--staged", "--block"]) == 2
    err = capsys.readouterr().err
    assert "IndexError" in err
    assert "did not run" in err
    assert leaked not in err
    assert err.count("\n") == 1


def test_main_import_failure_returns_2(repo: Path, monkeypatch, capsys) -> None:  # type: ignore[no-untyped-def]
    monkeypatch.chdir(repo)
    monkeypatch.setitem(sys.modules, "app.review.engine", None)

    assert main(["review", "--staged"]) == 2
    assert "ModuleNotFoundError" in capsys.readouterr().err


def test_git_error_message_is_escaped(repo: Path, monkeypatch, capsys) -> None:  # type: ignore[no-untyped-def]
    from app.review import engine
    from app.review.git import GitError

    monkeypatch.chdir(repo)

    def fail(*args: object, **kwargs: object) -> None:
        raise GitError("bad\x1b[2Kpath")

    monkeypatch.setattr(engine, "review_staged", fail)

    assert main(["review", "--staged"]) == 2
    err = capsys.readouterr().err
    assert "\x1b" not in err
    assert "bad\\x1b[2Kpath" in err


def test_accept_reviewed_env_var(repo: Path, stage) -> None:  # type: ignore[no-untyped-def]
    stage({"web/a.test.js": SELF_ACCEPTED_SKIP})

    blocked = run_cli(repo, "review", "--staged", "--block")
    assert blocked.returncode == 1

    accepted = run_cli(
        repo, "review", "--staged", "--block", env={"RIP_ACCEPT_REVIEWED": "1"}
    )
    assert accepted.returncode == 0
    assert b"Self-accepted in this commit" in accepted.stdout
    assert b"RIP_ACCEPT_REVIEWED" not in accepted.stdout
    assert b"RIP_ACCEPT_REVIEWED" not in blocked.stdout
    assert NOTE.encode() not in accepted.stdout + blocked.stdout

    for other in ("true", "0", "yes", ""):
        result = run_cli(
            repo, "review", "--staged", "--block", env={"RIP_ACCEPT_REVIEWED": other}
        )
        assert result.returncode == 1, other


def test_accept_reviewed_env_var_never_accepts_secret_file(repo: Path, stage) -> None:  # type: ignore[no-untyped-def]
    stage({".env": "TOKEN=" + "q" * 8 + "-not-real\n"})

    result = run_cli(repo, "review", "--staged", env={"RIP_ACCEPT_REVIEWED": "1"})

    assert result.returncode == 1


def test_help_documents_env_override(capsys) -> None:  # type: ignore[no-untyped-def]
    with pytest.raises(SystemExit) as stop:
        main(["review", "--help"])

    assert stop.value.code == 0
    help_text = capsys.readouterr().out
    assert "RIP_ACCEPT_REVIEWED=1" in help_text
    assert "agent can set it too" in help_text


# --- rip review --staged --ask-model ------------------------------------------------

import json  # noqa: E402
from collections.abc import Callable, Iterator  # noqa: E402

from app.chat.exceptions import ChatProviderError  # noqa: E402
from app.chat.models import ChatPrompt, ChatResponse  # noqa: E402
from app.chat.providers import ChatProvider  # noqa: E402
from app.review.opinion.model_choice import ReviewModel  # noqa: E402
from tests.review.conftest import git  # noqa: E402


class _Scripted(ChatProvider):
    def __init__(self, answers: list[str | BaseException], log: list[str]) -> None:
        self.answers = answers
        self.log = log

    def generate(self, prompt: ChatPrompt) -> ChatResponse:
        self.log.append("request")
        answer = self.answers.pop(0)
        if isinstance(answer, BaseException):
            raise answer
        return ChatResponse(content=answer)

    def stream(self, prompt: ChatPrompt) -> Iterator[str]:  # type: ignore[override]
        raise AssertionError("the reviewer never streams")


ONE_PROBLEM = (
    "BEHAVIOUR\n- [E1] Before: x was 1. Now: x is 2.\n\nPROBLEMS\n"
    "PROBLEM: It breaks the lookup [E1]\nFAILS WHEN: x is empty"
)


@pytest.fixture
def staged_edit(repo: Path, stage, monkeypatch) -> Path:  # type: ignore[no-untyped-def]
    stage({"a.py": "".join(f"line{n} = {n}\n" for n in range(1, 11))})
    git(repo, "commit", "-q", "-m", "first")
    stage({"a.py": "".join(f"line{n} = {n}\n" for n in range(1, 5)) + "x = 2\n" + "".join(f"line{n} = {n}\n" for n in range(6, 11))})
    monkeypatch.chdir(repo)
    return repo


@pytest.fixture
def fake_model(monkeypatch) -> Callable[..., list[str]]:  # type: ignore[no-untyped-def]
    def install(
        first: list[str | BaseException], second: list[str | BaseException] | None = None
    ) -> list[str]:
        log: list[str] = []
        model = ReviewModel(
            name="fake-model",
            runs_on="this machine",
            first_look=lambda: _Scripted(first, log),
            second_look=lambda: _Scripted(second or [], log),
        )
        monkeypatch.setattr("app.cli._review_model", lambda: model)
        return log

    return install


def _ask(*extra: str) -> int:
    return main(["review", "--staged", "--ask-model", *extra])


@pytest.mark.parametrize(
    "argv",
    [
        ["review", "--staged", "--all"],
        ["review", "--ask-model", "--install-hook"],
        ["review", "--ask-model"],
        ["review", "--staged", "--ask-model", "--uninstall-hook"],
    ],
)
def test_ask_model_flag_misuse_is_a_usage_error(argv: list[str], repo: Path, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    monkeypatch.chdir(repo)

    with pytest.raises(SystemExit) as stop:
        main(argv)

    assert stop.value.code == 2
    assert not (repo / ".git" / "hooks" / "pre-commit").exists()


def test_ask_model_prints_the_pattern_report_then_the_opinion(
    staged_edit: Path, fake_model, capfd
) -> None:  # type: ignore[no-untyped-def]
    log = fake_model([ONE_PROBLEM], ["It does.\nVERDICT: CONFIRMED"])

    assert _ask() == 0

    out = capfd.readouterr().out
    assert out.index("rip review --staged") < out.index("Opinion of fake-model on this machine.")
    assert "What changed — check that you meant each of these" in out
    assert "a.py:" in out and "Before: x was 1. Now: x is 2." in out
    assert "The model raised 1 possible problem: 1 confirmed by its second look, 0 rejected, 0 not checked. --all shows them." in out
    assert "Possible problems (1)" not in out
    assert "Second look: confirmed." not in out
    assert log == ["request", "request"]


def test_ask_model_all_shows_the_problem_with_its_second_look(
    staged_edit: Path, fake_model, capfd
) -> None:  # type: ignore[no-untyped-def]
    fake_model([ONE_PROBLEM], ["It does.\nVERDICT: CONFIRMED"])

    assert _ask("--all") == 0

    out = capfd.readouterr().out
    assert "Possible problems (1)" in out
    assert "Second look: confirmed." in out
    assert "hidden by default" not in out


def test_full_text_output_example(staged_edit: Path, fake_model, capfd) -> None:  # type: ignore[no-untyped-def]
    fake_model([ONE_PROBLEM], ["It does.\nVERDICT: CONFIRMED"])
    stage_file = staged_edit / "package-lock.json"
    stage_file.write_text("{}\n", encoding="utf-8")
    git(staged_edit, "add", "package-lock.json")

    _ask()

    out = capfd.readouterr().out
    print(out)  # shown with -s; the task report holds one full example
    assert "Not reviewed: package-lock.json (lock file)" in out


def test_exit_codes_for_block_failure_and_both(
    staged_edit: Path, stage, fake_model, capfd
) -> None:  # type: ignore[no-untyped-def]
    fake_model([ONE_PROBLEM], ["VERDICT: REJECTED"])
    assert _ask() == 0
    capfd.readouterr()

    fake_model([ChatProviderError("Ollama is not running at localhost:11434.")])
    assert _ask() == 2
    captured = capfd.readouterr()
    assert "Ollama is not running at localhost:11434." in captured.err
    assert "rip review --staged" in captured.out  # the pattern report still came first
    assert "Opinion of" not in captured.out

    stage({".env": "TOKEN=abcdefghijklmnopqrstuvwxyz\n"})
    fake_model([ONE_PROBLEM], ["VERDICT: CONFIRMED"])
    assert _ask() == 1  # a block wins, and the opinion was still given
    assert "Opinion of fake-model" in capfd.readouterr().out

    fake_model([ChatProviderError("down")])
    assert _ask() == 1


def test_an_unexpected_error_is_named_by_type_only(
    staged_edit: Path, fake_model, capfd
) -> None:  # type: ignore[no-untyped-def]
    fake_model([RuntimeError("code-that-must-not-print")])

    assert _ask() == 2

    captured = capfd.readouterr()
    assert "RuntimeError" in captured.err
    assert "code-that-must-not-print" not in captured.err + captured.out
    assert "rip review --staged" in captured.out


def test_a_model_configuration_error_is_shown_as_it_is(
    staged_edit: Path, monkeypatch, capfd
) -> None:  # type: ignore[no-untyped-def]
    from app.llm.exceptions import ModelConfigurationError

    def refuse() -> ReviewModel:
        raise ModelConfigurationError("Review has no model of its own. Set capabilities.review.")

    monkeypatch.setattr("app.cli._review_model", refuse)

    assert _ask() == 2

    captured = capfd.readouterr()
    assert "Set capabilities.review." in captured.err
    assert "rip review --staged" in captured.out


def test_nothing_staged_makes_no_request(repo: Path, fake_model, monkeypatch, capfd) -> None:  # type: ignore[no-untyped-def]
    log = fake_model([])
    monkeypatch.chdir(repo)

    assert _ask() == 0

    assert log == []
    assert "Nothing to review: no staged changes the model can read." in capfd.readouterr().out


def test_json_is_one_document_with_the_opinion(staged_edit: Path, fake_model, capfd) -> None:  # type: ignore[no-untyped-def]
    fake_model([ONE_PROBLEM], ["VERDICT: REJECTED"])

    assert _ask("--json", "--all") == 0

    document = json.loads(capfd.readouterr().out)
    assert document["opinion_error"] is None
    assert document["opinion"]["model"] == "fake-model"
    assert document["opinion"]["problems"][0]["second_look"] == "rejected"  # all problems, shown or not
    assert "findings" in document


def test_json_failure_gives_a_null_opinion_and_the_error(
    staged_edit: Path, fake_model, capfd
) -> None:  # type: ignore[no-untyped-def]
    fake_model([ChatProviderError("model is down")])

    assert _ask("--json") == 2

    document = json.loads(capfd.readouterr().out)
    assert document["opinion"] is None
    assert document["opinion_error"] == "model is down"


def test_json_without_ask_model_has_no_opinion_keys(staged_edit: Path, capfd) -> None:  # type: ignore[no-untyped-def]
    assert main(["review", "--staged", "--json"]) == 0

    document = json.loads(capfd.readouterr().out)
    assert "opinion" not in document


def test_progress_goes_to_stderr_only_on_a_terminal(
    staged_edit: Path, fake_model, monkeypatch, capfd
) -> None:  # type: ignore[no-untyped-def]
    fake_model([ONE_PROBLEM], ["VERDICT: CONFIRMED"])
    assert _ask() == 0
    assert "Reading part" not in capfd.readouterr().err

    fake_model([ONE_PROBLEM], ["VERDICT: CONFIRMED"])
    monkeypatch.setattr("app.cli._stderr_is_terminal", lambda: True)
    assert _ask("--json") == 0
    captured = capfd.readouterr()
    assert "Reading part 1 of 1…" in captured.err
    assert "Checking problem 1 of 1…" in captured.err
    json.loads(captured.out)  # standard output is still only the document


def test_ctrl_c_stops_closes_the_review_and_exits_130(
    staged_edit: Path, fake_model, monkeypatch, capfd
) -> None:  # type: ignore[no-untyped-def]
    from app.review.opinion.models import Progress

    fake_model([])
    closed: list[bool] = []

    def generator(repo: Path, choose: Callable[[], ReviewModel]) -> Iterator[Progress]:
        try:
            yield Progress(step="reading", number=1, total=1)
            yield Progress(step="reading", number=1, total=2)
        finally:
            closed.append(True)

    monkeypatch.setattr("app.review.opinion.reviewer.review_staged_with", generator)
    monkeypatch.setattr("app.cli._stderr_is_terminal", lambda: True)
    calls: list[int] = []

    def interrupt(text: str) -> None:
        calls.append(1)
        if len(calls) == 2:
            raise KeyboardInterrupt

    monkeypatch.setattr("app.cli._progress", interrupt)

    assert _ask() == 130

    captured = capfd.readouterr()
    assert "Stopped." in captured.err
    assert closed == [True]
    assert "Opinion of" not in captured.out


def test_model_text_cannot_reach_the_terminal_raw(staged_edit: Path, fake_model, capfd) -> None:  # type: ignore[no-untyped-def]
    credential = "ghp_" + "a1B2c3D4e5F6g7H8i9J0k1L2m3N4o5P6q7R8"
    hostile = (
        "BEHAVIOUR\n- [E1] Before: \x1b[2Kx \u202eevil "
        f"{NOTE} {credential}\n\nPROBLEMS\nNO PROBLEMS"
    )
    fake_model([hostile])

    assert _ask() == 0

    out = capfd.readouterr().out
    assert "\x1b" not in out and "\u202e" not in out
    assert "rip: accepted" not in out
    assert credential not in out


@pytest.mark.parametrize(
    "args",
    [["review", "--staged"], ["review", "--staged", "--json"], ["review", "--staged", "--block"]],
)
def test_without_ask_model_no_model_code_is_imported(staged_edit: Path, args: list[str]) -> None:  # type: ignore[no-untyped-def]
    result = subprocess.run(
        [sys.executable, "-X", "importtime", "-m", "app.cli", *args],
        cwd=staged_edit,
        env={**os.environ, "PYTHONPATH": str(BACKEND)},
        capture_output=True,
        check=False,
    )

    assert result.returncode == 0, result.stderr.decode("utf-8", "replace")[-500:]
    loaded = {
        line.split("|")[-1].strip()
        for line in result.stderr.decode("utf-8", "replace").splitlines()
        if "|" in line
    }
    forbidden = ("app.review.opinion", "app.llm", "app.chat", "ollama", "pydantic")
    assert [m for m in loaded if m.startswith(forbidden)] == []


def test_the_hook_command_imports_no_model_code(staged_edit: Path) -> None:  # type: ignore[no-untyped-def]
    from app.review.hook import _LAUNCHER, hook_command

    # The hook runs the launcher with exactly these arguments.
    assert "-c '" + _LAUNCHER + "' review --staged" in hook_command(
        block=False, python=Path(sys.executable)
    )
    result = subprocess.run(
        [sys.executable, "-X", "importtime", "-I", "-c", _LAUNCHER, "review", "--staged"],
        cwd=staged_edit,
        env={**os.environ, "PYTHONPATH": str(BACKEND)},
        capture_output=True,
        check=False,
    )

    text = result.stderr.decode("utf-8", "replace")
    assert result.returncode == 0, text[-500:]
    forbidden = ("app.review.opinion", "app.llm", "app.chat", "ollama", "pydantic")
    loaded = [line.split("|")[-1].strip() for line in text.splitlines() if "|" in line]
    assert "app.cli" in loaded
    assert [m for m in loaded if m.startswith(forbidden)] == []


def test_help_says_json_can_exit_2_while_the_report_says_0(capsys) -> None:  # type: ignore[no-untyped-def]
    with pytest.raises(SystemExit):
        main(["review", "--help"])

    help_text = " ".join(capsys.readouterr().out.split())
    assert "exits with 2 while the report's" in help_text and '"exit_code" is still 0' in help_text


def test_json_with_a_failed_model_exits_2_while_the_report_exit_code_is_0(
    staged_edit: Path, fake_model, capfd
) -> None:  # type: ignore[no-untyped-def]
    fake_model([ChatProviderError("model is down")])

    assert _ask("--json") == 2

    assert json.loads(capfd.readouterr().out)["exit_code"] == 0


def test_json_output_has_no_raw_escape_or_bidi_character_from_model_text_or_a_path(
    repo: Path, stage, fake_model, monkeypatch, capfd
) -> None:  # type: ignore[no-untyped-def]
    path = "a\u202ereversed.py"
    stage({path: "".join(f"line{n} = {n}\n" for n in range(1, 11))})
    git(repo, "commit", "-q", "-m", "first")
    stage({path: "".join(f"line{n} = {n}\n" for n in range(1, 5)) + "x = 2\n" + "".join(f"line{n} = {n}\n" for n in range(6, 11))})
    monkeypatch.chdir(repo)
    hostile = (
        "BEHAVIOUR\n- [E1] Before: \x1b[2Kx \u202eevil \u200b\x9b done\n\nPROBLEMS\n"
        "PROBLEM: It \x1b]0;title\x07 breaks [E1]\nFAILS WHEN: \u2066x\u2069"
    )
    fake_model([hostile], ["It \x1b[31mcannot\u202e.\nVERDICT: CONFIRMED"])

    assert _ask("--json") == 0

    raw = capfd.readouterr().out
    for bad in ("\x1b", "\u202e", "\u200b", "\x9b", "\x07", "\u2066", "\u2069"):
        assert bad not in raw
    assert json.loads(raw)["opinion"] is not None


def test_text_output_escapes_a_path_in_a_file_without_a_clear_answer(
    repo: Path, stage, fake_model, monkeypatch, capfd
) -> None:  # type: ignore[no-untyped-def]
    path = "b\u202eevil.py"
    stage({path: "".join(f"line{n} = {n}\n" for n in range(1, 11))})
    git(repo, "commit", "-q", "-m", "first")
    stage({path: "x = 2\n" + "".join(f"line{n} = {n}\n" for n in range(2, 11))})
    monkeypatch.chdir(repo)
    fake_model(["I cannot say.", "Still nothing."])

    assert _ask() == 0

    out = capfd.readouterr().out
    assert "No clear answer about problems in: " in out
    assert "\u202e" not in out and "\x1b" not in out
    assert r"\u{202e}" in out


# --- the command's own choice of model -------------------------------------


def _config_file(tmp_path: Path, monkeypatch, *, review: bool, primary_url: str) -> Path:  # type: ignore[no-untyped-def]
    from app.dependencies import providers
    from app.llm.store import ModelConfigStore
    from app.llm.config import (
        Capability,
        ModelConfiguration,
        ModelRef,
        ProviderConfig,
        ProviderType,
    )

    configuration = ModelConfiguration(
        providers={
            "local": ProviderConfig(type=ProviderType.OLLAMA, base_url="http://localhost:11434"),
            "far": ProviderConfig(type=ProviderType.OLLAMA, base_url=primary_url),
        },
        primary=ModelRef(provider="far", model="big:70b"),
        capabilities={Capability.REVIEW: ModelRef(provider="local", model="review-model:8b")} if review else {},
        embedding=ModelRef(provider="local", model="embed"),
    )
    path = tmp_path / "models.json"
    path.write_text(configuration.model_dump_json(), encoding="utf-8")
    # The command reads this file through the product's own store. The store's
    # defaults are another configuration (a local primary, no review model), so a
    # file that is never read gives a different answer and the tests fail.
    defaults = ModelConfiguration(
        providers={"local": ProviderConfig(type=ProviderType.OLLAMA, base_url="http://localhost:11434")},
        primary=ModelRef(provider="local", model="default-model:1b"),
        embedding=ModelRef(provider="local", model="embed"),
    )
    store = ModelConfigStore(path=path, defaults=defaults)
    monkeypatch.setattr(providers, "get_model_config_store", lambda: store)
    return path


def test_the_command_chooses_the_review_model_from_the_configuration_file(
    staged_edit: Path, tmp_path: Path, monkeypatch, capfd
) -> None:  # type: ignore[no-untyped-def]
    _config_file(tmp_path, monkeypatch, review=True, primary_url="http://gpu.example.com:11434")
    built: list[tuple[str, bool | None]] = []
    log: list[str] = []

    def fake_build(configuration, effective, ollama, **kwargs):  # type: ignore[no-untyped-def]
        built.append((effective.model, effective.think))
        return _Scripted([ONE_PROBLEM] if effective.think is False else ["It cannot.\nVERDICT: CONFIRMED"], log)

    monkeypatch.setattr("app.review.opinion.model_choice.build_chat_provider", fake_build)

    assert _ask("--json") == 0

    document = json.loads(capfd.readouterr().out)
    assert document["opinion"]["model"] == "review-model:8b"
    assert document["opinion"]["runs_on"] == "this machine"
    assert built == [("review-model:8b", False), ("review-model:8b", True)]


def test_the_command_refuses_a_primary_model_that_runs_elsewhere_and_asks_nothing(
    staged_edit: Path, tmp_path: Path, monkeypatch, capfd
) -> None:  # type: ignore[no-untyped-def]
    _config_file(tmp_path, monkeypatch, review=False, primary_url="http://gpu.example.com:11434")
    built: list[object] = []
    monkeypatch.setattr(
        "app.review.opinion.model_choice.build_chat_provider", lambda *a, **k: built.append(1)
    )

    assert _ask() == 2

    err = capfd.readouterr().err
    assert "gpu.example.com" in err and "capabilities.review" in err
    assert built == []


def test_nothing_staged_does_not_choose_a_model_even_if_the_configuration_is_broken(
    repo: Path, monkeypatch, capfd
) -> None:  # type: ignore[no-untyped-def]
    from app.llm.exceptions import ModelConfigurationError

    def refuse() -> ReviewModel:
        raise ModelConfigurationError("Review has no model of its own. Set capabilities.review.")

    monkeypatch.setattr("app.cli._review_model", refuse)
    monkeypatch.chdir(repo)

    assert _ask() == 0

    captured = capfd.readouterr()
    assert "Nothing to review: no staged changes the model can read." in captured.out
    assert "capabilities.review" not in captured.err + captured.out


def test_only_a_secret_file_staged_does_not_choose_a_model(
    repo: Path, stage, monkeypatch, capfd
) -> None:  # type: ignore[no-untyped-def]
    def refuse() -> ReviewModel:
        raise AssertionError("no model may be chosen")

    stage({".env": "TOKEN=1\n"})
    monkeypatch.setattr("app.cli._review_model", refuse)
    monkeypatch.chdir(repo)

    _ask()

    out = capfd.readouterr().out
    assert "Nothing to review: no staged changes the model can read." in out
    assert ".env (secret file)" in out


@pytest.mark.parametrize("ask", [False, True])
def test_json_output_ends_with_one_new_line(
    ask: bool, staged_edit: Path, fake_model, capfd
) -> None:  # type: ignore[no-untyped-def]
    fake_model([ONE_PROBLEM], ["VERDICT: REJECTED"])

    main(["review", "--staged", "--json", *(["--ask-model"] if ask else [])])

    out = capfd.readouterr().out
    assert out.endswith("}\n") and not out.endswith("\n\n")


# --- a staged secret file blocks even when the report cannot be shown ---------------


class _BrokenOutput:
    """A standard stream whose every write fails, like a closed pipe."""

    encoding = "utf-8"

    @property
    def buffer(self) -> "_BrokenOutput":
        return self

    def write(self, data: object) -> int:
        raise OSError("broken-text-that-must-not-print")

    def flush(self) -> None:
        raise OSError("broken-text-that-must-not-print")


def _explode(*args: object, **kwargs: object) -> str:
    raise RuntimeError("boom")


@pytest.mark.parametrize("extra", [[], ["--json"], ["--block"]])
def test_secret_file_blocks_when_rendering_crashes(
    repo: Path, stage, monkeypatch, capsys, extra: list[str]  # type: ignore[no-untyped-def]
) -> None:
    stage({".env": "A=1\n", "sub/k\u202e.pem": "A=1\n"})
    monkeypatch.chdir(repo)
    monkeypatch.setattr("app.review.report.render_text", _explode)
    monkeypatch.setattr("app.review.report.render_json", _explode)

    assert main(["review", "--staged", *extra]) == 1

    err = capsys.readouterr().err
    assert "RIP-S3  .env\n" in err
    assert "RIP-S3  sub/k\\u{202e}.pem\n" in err
    assert "boom" not in err and "did not run" not in err


def test_secret_file_blocks_when_writing_fails(
    repo: Path, stage, monkeypatch, capsys  # type: ignore[no-untyped-def]
) -> None:
    stage({".env": "A=1\n"})
    monkeypatch.chdir(repo)
    monkeypatch.setattr(sys, "stdout", _BrokenOutput())

    assert main(["review", "--staged"]) == 1

    err = capsys.readouterr().err
    assert "RIP-S3  .env\n" in err
    assert "must-not-print" not in err


def test_secret_file_blocks_when_stderr_fails_too(
    repo: Path, stage, monkeypatch  # type: ignore[no-untyped-def]
) -> None:
    stage({".env": "A=1\n"})
    monkeypatch.chdir(repo)
    monkeypatch.setattr(sys, "stdout", _BrokenOutput())
    monkeypatch.setattr(sys, "stderr", _BrokenOutput())

    assert main(["review", "--staged"]) == 1


def test_secret_file_blocks_when_the_opinion_cannot_be_written(
    staged_edit: Path, stage, fake_model, monkeypatch, capfd  # type: ignore[no-untyped-def]
) -> None:
    stage({".env": "A=1\n"})
    fake_model([ONE_PROBLEM], ["VERDICT: CONFIRMED"])
    monkeypatch.setattr("app.cli._ask_model", _explode)

    assert _ask() == 1
    assert "RIP-S3  .env\n" in capfd.readouterr().err


def test_a_report_that_cannot_be_shown_is_an_error_when_nothing_blocks(
    repo: Path, stage, monkeypatch, capsys  # type: ignore[no-untyped-def]
) -> None:
    stage({"a.py": "x = 1\n"})
    monkeypatch.chdir(repo)
    monkeypatch.setattr("app.review.report.render_text", _explode)

    assert main(["review", "--staged"]) == 2
    assert "did not run (RuntimeError)" in capsys.readouterr().err


@pytest.mark.parametrize("streams", [("stdout",), ("stdout", "stderr")])
def test_secret_file_blocks_when_the_reader_of_the_output_is_gone(
    repo: Path, stage, streams: tuple[str, ...]  # type: ignore[no-untyped-def]
) -> None:
    # A real process: Python itself exits with 120 if its last flush fails,
    # which the hook would read as "RIP did not run".
    stage({".env": "A=1\n"})
    read_end, write_end = os.pipe()
    os.close(read_end)
    try:
        process = subprocess.run(
            [sys.executable, "-m", "app.cli", "review", "--staged"],
            cwd=repo,
            env={**os.environ, "PYTHONPATH": str(BACKEND)},
            stdout=write_end,
            stderr=write_end if "stderr" in streams else subprocess.PIPE,
            check=False,
        )
    finally:
        os.close(write_end)

    assert process.returncode == 1
