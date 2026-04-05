from unittest.mock import patch

import pytest
from elmsley.server import app
from elmsley.types import Message, Role
from fastapi.testclient import TestClient


@pytest.fixture()
def client():
    return TestClient(app, raise_server_exceptions=True)


def _parse_sse(lines: list[str]) -> list[dict]:
    """Parse raw SSE lines into list of {event, data} dicts."""
    events = []
    current: dict = {}
    for line in lines:
        if line.startswith("event:"):
            current["event"] = line.removeprefix("event:").strip()
        elif line.startswith("data:"):
            current["data"] = line.removeprefix("data:").strip()
        elif line == "" and current:
            events.append(current)
            current = {}
    if current:
        events.append(current)
    return events


def test_index_returns_html(client):
    r = client.get("/")
    assert r.status_code == 200
    assert "text/html" in r.headers["content-type"]
    assert "<html" in r.text.lower()


def test_manifest_returned(client):
    r = client.get("/manifest.json")
    assert r.status_code == 200
    data = r.json()
    assert "name" in data


def test_chat_streams_token_and_done(client):
    fake_history = [
        Message(role=Role.USER, content="hi"),
        Message(role=Role.ASSISTANT, content="hello"),
    ]

    async def fake_loop(user_input, history, config, on_token, **_kwargs):
        on_token("hello")
        return fake_history

    with patch("elmsley.server.run_agent_loop", new=fake_loop):
        with client.stream("POST", "/chat", json={"message": "hi", "session_id": ""}) as r:
            assert r.status_code == 200
            lines = list(r.iter_lines())

    events = _parse_sse(lines)
    types = [e["event"] for e in events]
    assert "session" in types
    assert "token" in types
    assert "done" in types
    token_events = [e for e in events if e["event"] == "token"]
    assert token_events[0]["data"] == "hello"


def test_session_history_persisted(client):
    """Second request in same session sees prior history."""
    calls: list[list] = []

    async def fake_loop(user_input, history, config, on_token, **_kwargs):
        calls.append(list(history))
        return [Message(role=Role.USER, content=user_input),
                Message(role=Role.ASSISTANT, content="ok")]

    with patch("elmsley.server.run_agent_loop", new=fake_loop):
        session_id = None
        with client.stream("POST", "/chat", json={"message": "first", "session_id": ""}) as r:
            lines = list(r.iter_lines())
        events = _parse_sse(lines)
        session_id = next(e["data"] for e in events if e["event"] == "session")

        with client.stream(
            "POST", "/chat", json={"message": "second", "session_id": session_id}
        ) as r:
            list(r.iter_lines())

    assert len(calls) == 2
    assert len(calls[0]) == 0       # first turn: empty history
    assert len(calls[1]) == 2       # second turn: 2 messages from first turn
