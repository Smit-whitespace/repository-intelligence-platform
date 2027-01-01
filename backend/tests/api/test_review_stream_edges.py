"""The review stream at its edges: a client that leaves, a staged secret file, a linked folder."""

import asyncio
import gc
import os
import subprocess
import time
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock

import pytest
from fastapi import FastAPI
from fastapi.responses import StreamingResponse
from fastapi.testclient import TestClient

from app.api.routes import review as review_route
from app.review.opinion.models import Progress
from tests.api.test_review_stream import (
    ONE_PROBLEM,
    _events,
    _model,
    _stream,
    _use,
    client,  # noqa: F401  (the fixture)
    staged,  # noqa: F401  (the fixture)
)
from tests.review.conftest import git

REQUEST_SECONDS = 0.1
"""One pretend request to the model. Small, so the test never waits long."""


@pytest.mark.parametrize("asgi_spec", ["2.3", "2.4"])
def test_a_client_that_disconnects_through_asgi_gets_no_further_request(
    monkeypatch: pytest.MonkeyPatch, asgi_spec: str
) -> None:
    """Through the real ASGI interface, a disconnect lets the request already
    running finish (it is not interrupted) and starts no later one."""

    log: list[str] = []

    def fake_review(*args: Any) -> Iterator[Progress]:
        try:
            for number in range(1, 6):
                log.append(f"request {number} start")
                time.sleep(REQUEST_SECONDS)  # the blocking model request
                log.append(f"request {number} end")
                yield Progress(step="reading", number=number, total=5)
        finally:
            log.append("review closed")

    class _Change:
        parts = [1]
        left_out: list[Any] = []

    monkeypatch.setattr(review_route, "review_staged", lambda *a, **k: SimpleNamespace(findings=()))
    monkeypatch.setattr(review_route, "render_json", lambda report: "{}")
    monkeypatch.setattr(review_route, "impact_or_error", lambda *a: ({}, None))
    monkeypatch.setattr(review_route, "read_staged_change", lambda top: _Change())
    monkeypatch.setattr(review_route, "review_change", fake_review)

    small = FastAPI()

    @small.get("/s")
    def stream() -> StreamingResponse:
        return StreamingResponse(
            review_route.review_events(Path("."), MagicMock(), lambda: None),
            media_type="text/event-stream",
        )

    bodies: list[bytes] = []
    scope = {
        "type": "http", "asgi": {"version": "3.0", "spec_version": asgi_spec},
        "http_version": "1.1", "method": "GET", "path": "/s", "raw_path": b"/s",
        "query_string": b"", "headers": [], "server": ("t", 80), "client": ("c", 1),
        "scheme": "http", "root_path": "",
    }

    async def run() -> None:
        left = asyncio.Event()
        started = asyncio.Event()

        async def receive() -> dict[str, str]:
            await started.wait()
            await left.wait()
            return {"type": "http.disconnect"}

        async def send(message: dict[str, Any]) -> None:
            if left.is_set() and asgi_spec == "2.4":
                raise OSError("client gone")
            body = message.get("body", b"")
            if message["type"] == "http.response.body" and body:
                bodies.append(body)
                if b"progress" in body:
                    left.set()
            started.set()

        try:
            await small(scope, receive, send)  # type: ignore[arg-type]
        except BaseException:  # noqa: BLE001  (a disconnect may surface as an error)
            pass
        await asyncio.sleep(REQUEST_SECONDS * 3)

    asyncio.run(run())
    gc.collect()

    assert any(b"progress" in body for body in bodies)
    assert "request 3 start" not in log  # nothing started after the client left
    assert "request 5 end" not in log
    assert log[-1] == "review closed" and log.count("review closed") == 1


SECRET = "AKIA" + "Q7ZP3XK9M2WB5TNH"


def test_a_staged_secret_file_is_left_out_and_never_reaches_the_stream_or_the_model(
    client: TestClient, staged: Path  # noqa: F811
) -> None:
    (staged / ".env").write_text(f"AWS_KEY={SECRET}\nHOST=private-db\n", encoding="utf-8")
    git(staged, "add", ".env")
    seen: list[str] = []

    model = _model([ONE_PROBLEM], ["VERDICT: CONFIRMED"])
    first = model.first_look

    def recording_first() -> Any:
        provider = first()
        generate = provider.generate

        def spy(prompt: Any) -> Any:
            seen.append("\n".join(m.content for m in prompt.messages))
            return generate(prompt)

        provider.generate = spy  # type: ignore[method-assign]
        return provider

    _use(lambda: type(model)(model.name, model.runs_on, recording_first, model.second_look))

    response = _stream(client, staged)

    assert SECRET not in response.text and "private-db" not in response.text
    assert seen  # the model was asked, so the check below is not empty
    assert all(SECRET not in text and "private-db" not in text for text in seen)
    opinion = dict(_events(response))["opinion"]
    assert {"path": ".env", "reason": "secret file"} in opinion["left_out"]
    assert "a.py" in opinion["files"]


def _link_to(target: Path, link: Path) -> None:
    try:
        os.symlink(target, link, target_is_directory=True)
    except (OSError, NotImplementedError):
        if os.name != "nt":
            pytest.skip("Creating symlinks is not permitted on this system.")
        made = subprocess.run(
            ["cmd", "/c", "mklink", "/J", str(link), str(target)], capture_output=True
        )
        if made.returncode != 0:
            pytest.skip("Creating links is not permitted on this system.")


def test_a_project_folder_that_is_a_link_reviews_the_repository_it_points_at(
    client: TestClient, staged: Path, tmp_path: Path  # noqa: F811
) -> None:
    link = tmp_path / "linked-project"
    _link_to(staged, link)
    _use(lambda: _model([ONE_PROBLEM], ["VERDICT: CONFIRMED"]))

    response = _stream(client, link)

    assert response.status_code == 200
    names = [name for name, _ in _events(response)]
    assert names[0] == "checks" and names[-1] == "opinion"
    assert dict(_events(response))["opinion"]["files"] == ["a.py"]
