"""The optional AI assistant, against a stand-in model server running on this computer."""

from __future__ import annotations

import json
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any

import pytest
from conftest import SETUP
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from munshi.api.deps import CSRF_HEADER
from munshi.assistant.redact import Redactor
from munshi.platform.db import make_engine, make_session_factory
from munshi.platform.models import AuditLog, Person

USER = {"username": "me", "password": "correct horse battery"}


@contextmanager
def model_server(replies: list[dict[str, Any]]) -> Iterator[tuple[str, list[dict[str, Any]]]]:
    """Answers each request with the next canned reply and records what it was sent."""
    seen: list[dict[str, Any]] = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            seen.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
            body = json.dumps(replies[len(seen) - 1]).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *_: object) -> None:
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}/v1", seen
    finally:
        server.shutdown()
        server.server_close()


def message(
    content: str | None = None, calls: list[tuple[str, str]] | None = None
) -> dict[str, Any]:
    msg: dict[str, Any] = {"role": "assistant", "content": content}
    if calls:
        msg["tool_calls"] = [
            {"id": f"c{i}", "type": "function", "function": {"name": n, "arguments": a}}
            for i, (n, a) in enumerate(calls)
        ]
    return {"choices": [{"message": msg}]}


@pytest.fixture
def signed_in(client: TestClient) -> dict[str, str]:
    client.post("/api/auth/setup", json=USER | SETUP)
    return {CSRF_HEADER: client.post("/api/auth/login", json=USER).json()["csrf_token"]}


@pytest.fixture
def reader_factory(tmp_path: Path, db_key: str, engine: Any) -> sessionmaker[Session]:
    """What the app builds for the assistant: its own pool on the same database."""
    return make_session_factory(make_engine(tmp_path / "test.db", db_key))


def configure(client: TestClient, headers: dict[str, str], base_url: str, **extra: Any) -> Any:
    body = {
        "enabled": True,
        "provider": "openai_compatible",
        "model": "local-model",
        "base_url": base_url,
        "protect_identities": True,
    } | extra
    return client.put("/api/assistant/config", json=body, headers=headers)


def test_off_until_turned_on_and_the_key_is_never_returned(
    client: TestClient, signed_in: dict[str, str]
) -> None:
    first = client.get("/api/assistant/config").json()
    assert first["enabled"] is False and first["has_key"] is False

    no_key = client.put(
        "/api/assistant/config",
        json={"enabled": True, "provider": "anthropic", "model": ""},
        headers=signed_in,
    )
    assert no_key.status_code == 422

    ok = client.put(
        "/api/assistant/config",
        json={"enabled": True, "provider": "anthropic", "model": "", "api_key": "sk-secret-123"},
        headers=signed_in,
    )
    assert ok.status_code == 200
    assert ok.json()["has_key"] is True and ok.json()["model"]
    assert "sk-secret-123" not in client.get("/api/assistant/config").text

    assert client.delete("/api/assistant/key", headers=signed_in).status_code == 204
    after = client.get("/api/assistant/config").json()
    assert after["has_key"] is False and after["enabled"] is False


@pytest.mark.parametrize("url", ["http://example.com/v1", "ftp://x/v1", "not a url", ""])
def test_a_server_address_must_be_https_or_this_computer(
    client: TestClient, signed_in: dict[str, str], url: str
) -> None:
    assert configure(client, signed_in, url).status_code == 422


def test_chat_is_refused_while_the_assistant_is_off(
    client: TestClient, signed_in: dict[str, str]
) -> None:
    res = client.post(
        "/api/assistant/chat",
        headers=signed_in,
        json={"messages": [{"role": "user", "content": "hi"}]},
    )
    assert res.status_code == 409


def test_a_question_runs_read_only_tools_and_names_stay_on_this_computer(
    client: TestClient,
    signed_in: dict[str, str],
    session_factory: sessionmaker[Session],
    reader_factory: sessionmaker[Session],
) -> None:
    with session_factory() as db:
        db.add(Person(name="Lata Verma", relationship="mother", bank_names=["LATA VERMA"]))
        db.commit()
    client.app.state.assistant_factory = reader_factory  # type: ignore[attr-defined]
    replies = [
        message(calls=[("munshi_reference", "{}")]),
        message("Person 1 is your mother. Nothing else is set up yet."),
    ]
    with model_server(replies) as (base, seen):
        assert configure(client, signed_in, base).status_code == 200
        res = client.post(
            "/api/assistant/chat",
            headers=signed_in,
            json={"messages": [{"role": "user", "content": "Who is Lata Verma?"}]},
        )
    assert res.status_code == 200, res.text
    out = res.json()
    assert "Lata Verma is your mother" in out["answer"]  # translated back for you
    assert [t["name"] for t in out["tools"]] == ["munshi_reference"]

    first, second = seen
    assert "Lata" not in json.dumps(first) and "Person 1" in first["messages"][-1]["content"]
    assert {t["function"]["name"] for t in first["tools"]} >= {"munshi_overview", "munshi_spending"}
    sent_back = next(m for m in second["messages"] if m["role"] == "tool")["content"]
    assert "Lata" not in sent_back and "Person 1" in sent_back

    with session_factory() as db:
        entry = db.scalars(select(AuditLog).where(AuditLog.action == "assistant.ask")).one()
    assert entry.details["tools"] == ["munshi_reference"]
    assert "Lata" not in json.dumps(entry.details) and "Who is" not in json.dumps(entry.details)


def test_names_go_unmasked_only_if_you_choose_that(
    client: TestClient,
    signed_in: dict[str, str],
    session_factory: sessionmaker[Session],
    reader_factory: sessionmaker[Session],
) -> None:
    with session_factory() as db:
        db.add(Person(name="Lata Verma", relationship="mother", bank_names=[]))
        db.commit()
    client.app.state.assistant_factory = reader_factory  # type: ignore[attr-defined]
    with model_server([message("Fine.")]) as (base, seen):
        configure(client, signed_in, base, protect_identities=False)
        client.post(
            "/api/assistant/chat",
            headers=signed_in,
            json={"messages": [{"role": "user", "content": "About Lata Verma?"}]},
        )
    assert "Lata Verma" in seen[0]["messages"][-1]["content"]


def test_a_provider_error_is_shown_without_the_key(
    client: TestClient, signed_in: dict[str, str]
) -> None:
    configure(client, signed_in, "http://127.0.0.1:9/v1", api_key="sk-secret-xyz")
    res = client.post("/api/assistant/test", headers=signed_in)
    assert res.status_code == 502
    assert "sk-secret-xyz" not in res.text


def test_redactor_masks_people_ids_and_long_numbers_and_translates_back() -> None:
    r = Redactor(["Lata Verma", "ROHIT VERMA"])
    sent = r.out("Paid lata verma 4000 via rohit@okexample, ref 600000100001, Rohit Verma too")
    assert "Lata" not in sent and "okexample" not in sent and "600000100001" not in sent
    assert "4000" in sent
    assert r.back("Person 1 and Person 2") in {
        "Lata Verma and ROHIT VERMA",
        "ROHIT VERMA and Lata Verma",
    }
    off = Redactor(["Lata Verma"], enabled=False)
    assert off.out("Lata Verma 600000100001") == "Lata Verma 600000100001"


def test_a_question_that_runs_past_the_deadline_is_stopped(
    session_factory: sessionmaker[Session], monkeypatch: pytest.MonkeyPatch
) -> None:
    from munshi.assistant import service
    from munshi.assistant.providers import ProviderError, Step, ToolCall
    from munshi.assistant.settings import AssistantSettings

    class SlowChat:
        rounds = 0

        def step(self) -> Step:
            SlowChat.rounds += 1
            clock[0] += service.DEADLINE_SECONDS / 2 + 1  # each lookup takes over half of it
            return Step("", [ToolCall("c", "list_people", {})])

        def answer_tools(self, results: list[tuple[ToolCall, str]]) -> None:
            pass

    clock = [1000.0]
    monkeypatch.setattr(service.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(service, "make_chat", lambda *_a, **_k: SlowChat())
    monkeypatch.setattr(service, "_run_tool", lambda *_a, **_k: "[]")
    cfg = AssistantSettings(enabled=True, provider="openai_compatible", model="m")
    with pytest.raises(ProviderError, match="too long"):
        service.ask(cfg, "key", [{"role": "user", "content": "hi"}], session_factory, [])
    assert SlowChat.rounds == 2 < service.MAX_ROUNDS  # stopped by the clock, not the round limit
