"""``GET /review/staged/stream``: the review of the staged changes, for the page."""

import json
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient

from app.api.routes import review as review_route
from app.chat.exceptions import ChatProviderError
from app.chat.models import ChatPrompt, ChatResponse
from app.chat.providers import ChatProvider
from app.core.storage.locations import project_metadata_path
from app.dependencies.providers import get_review_model_factory
from app.llm.exceptions import ModelConfigurationError
from app.main import app
from app.review.opinion.model_choice import ReviewModel
from tests.conftest import TEST_API_TOKEN
from tests.review.conftest import git

URL = "/api/v1/review/staged/stream"

ONE_PROBLEM = (
    "BEHAVIOUR\n- [E1] Before: x was 1. Now: x is 2.\n\nPROBLEMS\n"
    "PROBLEM: It breaks the lookup [E1]\nFAILS WHEN: x is empty"
)


class _Scripted(ChatProvider):
    def __init__(self, answers: list[str | BaseException]) -> None:
        self.answers = answers

    def generate(self, prompt: ChatPrompt) -> ChatResponse:
        answer = self.answers.pop(0)
        if isinstance(answer, BaseException):
            raise answer
        return ChatResponse(content=answer)

    def stream(self, prompt: ChatPrompt) -> Iterator[str]:  # type: ignore[override]
        raise AssertionError("the reviewer never streams")


def _model(
    first: list[str | BaseException],
    second: list[str | BaseException] | None = None,
) -> ReviewModel:
    return ReviewModel(
        name="fake-model",
        runs_on="this machine",
        first_look=lambda: _Scripted(first),
        second_look=lambda: _Scripted(second or []),
    )


def _lines(values: range) -> str:
    return "".join(f"line{n} = {n}\n" for n in values)


STAGED = _lines(range(1, 5)) + "x = 2\n" + _lines(range(6, 11))


@pytest.fixture
def client() -> Iterator[TestClient]:
    yield TestClient(app)
    app.dependency_overrides.clear()


def _use(model: Callable[[], ReviewModel]) -> list[int]:
    """Make the stream choose ``model``; the list counts how often it was asked."""

    asked: list[int] = []

    def choose() -> ReviewModel:
        asked.append(1)
        return model()

    app.dependency_overrides[get_review_model_factory] = lambda: choose
    return asked


def _register(folder: Path) -> None:
    metadata = project_metadata_path(folder)
    metadata.parent.mkdir(parents=True, exist_ok=True)
    metadata.write_bytes(b"{}")


@pytest.fixture
def staged(repo: Path, stage: Any) -> Path:
    stage({"a.py": _lines(range(1, 11))})
    git(repo, "commit", "-q", "-m", "first")
    stage({"a.py": STAGED})
    _register(repo)
    return repo


def _events(response: Any) -> list[tuple[str, Any]]:
    out = []
    for block in response.text.split("\n\n"):
        if not block.strip():
            continue
        name, data = block.split("\n")
        assert name.startswith("event: ") and data.startswith("data: ")
        out.append((name[len("event: ") :], json.loads(data[len("data: ") :])))
    return out


def _stream(client: TestClient, root: Path) -> Any:
    return client.get(URL, params={"root_directory": str(root)})


def test_the_events_come_in_order_and_the_opinion_keeps_the_rejected_problems(
    client: TestClient, staged: Path
) -> None:
    _use(lambda: _model([ONE_PROBLEM], ["It cannot.\nVERDICT: REJECTED"]))

    response = _stream(client, staged)

    assert response.status_code == 200
    assert "text/event-stream" in response.headers["content-type"]
    events = _events(response)
    assert [name for name, _ in events] == ["checks", "impact", "progress", "progress", "opinion"]
    assert "findings" in events[0][1] and "exit_code" in events[0][1]
    assert events[1][1]["others"] == [] and events[1][1]["items"] == []
    assert events[2][1] == {"phase": "reading", "number": 1, "total": 1}
    assert events[3][1] == {"phase": "checking", "number": 1, "total": 1}
    opinion = events[4][1]
    assert opinion["model"] == "fake-model"
    assert opinion["problems"][0]["second_look"] == "rejected"
    assert opinion["excerpts"]["E1"]["path"] == "a.py"
    assert opinion["changed_in_working_copy"] == []


def test_a_working_file_that_differs_from_the_staged_lines_is_listed(
    client: TestClient, staged: Path
) -> None:
    (staged / "a.py").write_text(STAGED.replace("line7 = 7", "line7 = 70"), encoding="utf-8")
    _use(lambda: _model([ONE_PROBLEM], ["VERDICT: CONFIRMED"]))

    opinion = dict(_events(_stream(client, staged)))["opinion"]

    assert opinion["changed_in_working_copy"] == ["E1"]


def test_a_changed_line_outside_the_excerpt_does_not_count(
    client: TestClient, staged: Path
) -> None:
    (staged / "a.py").write_text(STAGED + "line11 = 11\n", encoding="utf-8")
    _use(lambda: _model([ONE_PROBLEM], ["VERDICT: CONFIRMED"]))

    opinion = dict(_events(_stream(client, staged)))["opinion"]

    assert opinion["changed_in_working_copy"] == []


def test_a_deleted_working_file_counts_as_changed(client: TestClient, staged: Path) -> None:
    (staged / "a.py").unlink()
    _use(lambda: _model([ONE_PROBLEM], ["VERDICT: CONFIRMED"]))

    opinion = dict(_events(_stream(client, staged)))["opinion"]

    assert opinion["changed_in_working_copy"] == ["E1"]


def test_a_masked_line_is_not_taken_for_a_change(
    client: TestClient, repo: Path, stage: Any
) -> None:
    """The excerpt holds the masked line; the working file holds the real one."""

    token = "ghp_" + "a1B2c3D4e5F6g7H8i9J0k1L2"
    stage({"a.py": "one = 1\n"})
    git(repo, "commit", "-q", "-m", "first")
    stage({"a.py": f'one = 1\ntoken_text = "{token}"\n'})
    _register(repo)
    _use(lambda: _model(["BEHAVIOUR\n- [E1] Before: none. Now: a token.\n\nPROBLEMS\nNO PROBLEMS"]))

    response = _stream(client, repo)

    assert token not in response.text
    assert dict(_events(response))["opinion"]["changed_in_working_copy"] == []


def test_an_excerpt_of_only_removed_lines_is_never_listed(
    client: TestClient, repo: Path, stage: Any
) -> None:
    stage({"b.py": _lines(range(1, 4))})
    git(repo, "commit", "-q", "-m", "first")
    git(repo, "rm", "-q", "b.py")
    _register(repo)
    _use(lambda: _model(["BEHAVIOUR\n- [E1] Before: b existed. Now: it is gone.\n\nPROBLEMS\nNO PROBLEMS"]))

    opinion = dict(_events(_stream(client, repo)))["opinion"]

    assert opinion["excerpts"]["E1"]["start_line"] is None
    assert opinion["changed_in_working_copy"] == []


def test_a_path_that_masking_would_change_is_sent_without_a_way_to_open_it(
    client: TestClient, repo: Path, stage: Any
) -> None:
    name = "ghp_a1B2c3D4e5F6g7H8i9J0k1L2.py"
    stage({name: "one = 1\n"})
    git(repo, "commit", "-q", "-m", "first")
    stage({name: "one = 2\n"})
    _register(repo)
    _use(lambda: _model(["BEHAVIOUR\n- [E1] Before: one was 1. Now: it is 2.\n\nPROBLEMS\nNO PROBLEMS"]))

    response = _stream(client, repo)

    opinion = dict(_events(response))["opinion"]
    excerpt = opinion["excerpts"]["E1"]
    assert excerpt["path"] is None
    assert excerpt["start_line"] == 1
    assert "a1B2c3D4e5F6g7H8i9J0k1L2" not in response.text.split("event: opinion")[1]


def test_nothing_the_model_can_read_builds_no_model(
    client: TestClient, repo: Path, stage: Any
) -> None:
    stage({"package-lock.json": "{}\n"})
    _register(repo)
    asked = _use(lambda: _model([]))

    events = _events(_stream(client, repo))

    assert asked == []
    assert [name for name, _ in events] == ["checks", "impact", "opinion"]
    opinion = events[2][1]
    assert opinion["model"] == "" and opinion["runs_on"] == ""
    assert opinion["changes"] == [] and opinion["problems"] == []
    assert opinion["left_out"] == [{"path": "package-lock.json", "reason": "lock file"}]
    assert opinion["changed_in_working_copy"] == []


def test_a_provider_error_after_the_report_is_an_error_event(
    client: TestClient, staged: Path
) -> None:
    _use(lambda: _model([ChatProviderError("the model is not running")]))

    response = _stream(client, staged)

    assert response.status_code == 200
    events = _events(response)
    assert [name for name, _ in events] == ["checks", "impact", "progress", "error"]
    assert events[3][1] == {"status": 500, "detail": "the model is not running"}
    assert "findings" in events[0][1]


def test_a_model_that_cannot_be_chosen_is_an_error_event_after_the_report(
    client: TestClient, staged: Path
) -> None:
    def refuse() -> ReviewModel:
        raise ModelConfigurationError("The review model would send code elsewhere.")

    _use(refuse)

    events = _events(_stream(client, staged))

    assert [name for name, _ in events] == ["checks", "impact", "error"]
    assert events[2][1]["status"] == 400


def test_an_error_text_is_masked(client: TestClient, staged: Path) -> None:
    token = "ghp_" + "a1B2c3D4e5F6g7H8i9J0k1L2"
    _use(lambda: _model([ChatProviderError(f"the key {token} was refused")]))

    response = _stream(client, staged)

    assert token not in response.text


def test_an_unexpected_error_does_not_quote_its_text(client: TestClient, staged: Path) -> None:
    _use(lambda: _model([ValueError("secret staged text")]))

    events = _events(_stream(client, staged))

    assert events[-1][1] == {"status": 500, "detail": "Internal Server Error"}


def test_an_unregistered_folder_is_refused_before_the_stream(
    client: TestClient, repo: Path
) -> None:
    asked = _use(lambda: _model([]))

    response = _stream(client, repo)

    assert response.status_code == 403
    assert "registered" in response.json()["detail"]
    assert asked == []


def test_a_folder_that_is_not_a_git_repository_is_refused_before_the_stream(
    client: TestClient, tmp_path: Path
) -> None:
    folder = tmp_path / "plain"
    folder.mkdir()
    _register(folder)

    response = _stream(client, folder)

    assert response.status_code == 400
    assert "git" in response.json()["detail"].lower()


def test_a_subfolder_is_refused_before_the_stream_and_names_the_top(
    client: TestClient, staged: Path
) -> None:
    sub = staged / "pkg"
    sub.mkdir()
    _register(sub)

    response = _stream(client, sub)

    assert response.status_code == 400
    assert "top of its git repository" in response.json()["detail"]
    assert str(staged.resolve()) in response.json()["detail"]


def test_the_token_is_required() -> None:
    bare = TestClient(app)
    bare.headers.pop("Authorization")

    response = bare.get(URL, params={"root_directory": "x"})

    assert response.status_code == 401
    assert TEST_API_TOKEN not in response.text


def test_a_client_that_goes_away_stops_the_review(
    staged: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Closing the response's generator closes the review's, so no more requests are made."""

    closed: list[bool] = []

    def fake_review(*args: Any) -> Iterator[Any]:
        from app.review.opinion.models import Progress

        try:
            yield Progress(step="reading", number=1, total=3)
            raise AssertionError("asked for another request after the client left")
        finally:
            closed.append(True)

    monkeypatch.setattr(review_route, "review_change", fake_review)
    events = review_route.review_events(staged, MagicMock(), lambda: _model([]))

    assert next(events).startswith("event: checks")
    assert next(events).startswith("event: impact")
    assert next(events).startswith("event: progress")
    events.close()

    assert closed == [True]


def test_a_finding_says_when_masking_changed_its_path(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.review.models import Finding
    from app.review.report import ReviewedFinding, ReviewReport

    key = "sk-" + "a1B2c3D4" * 4
    plain = Finding("RIP-S1", "src/a.py", 4, "added", "m")
    masked = Finding("RIP-S1", f"src/{key}.py", 4, "added", "m")
    report = ReviewReport(
        findings=(
            ReviewedFinding(plain, False, False, None, False),
            ReviewedFinding(masked, False, False, None, False),
        ),
        checked_files=2,
        changed_lines=2,
        not_checked={},
        notes=0,
        seconds=0.1,
        blocking_requested=False,
    )
    monkeypatch.setattr(review_route, "review_staged", lambda *a, **k: report)
    monkeypatch.setattr(review_route, "read_staged_change", lambda top: MagicMock(parts=[]))
    monkeypatch.setattr(review_route, "_opinion_event", lambda opinion, workspace: "")

    first = next(iter(review_route.review_events(Path("."), MagicMock(), lambda: _model([]))))

    rows = json.loads(first.split("data: ", 1)[1])["findings"]
    assert [row["path_hidden"] for row in rows] == [False, True]
    assert key not in first
