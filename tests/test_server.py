import asyncio
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

from elmsley.server import _get_session, app
from elmsley.types import Message, Role, ToolCall


@pytest.fixture()
def client():
    return TestClient(app, raise_server_exceptions=True)


@pytest.fixture(autouse=True)
def clear_sessions():
    from elmsley import server as srv

    srv._sessions.clear()
    yield
    srv._sessions.clear()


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
    assert "status" in types
    assert "token" in types
    assert "done" in types
    token_events = [e for e in events if e["event"] == "token"]
    assert token_events[0]["data"] == "hello"


def test_session_history_persisted(client):
    """Second request in same session sees prior history."""
    calls: list[list] = []

    async def fake_loop(user_input, history, config, on_token, **_kwargs):
        calls.append(list(history))
        return [
            Message(role=Role.USER, content=user_input),
            Message(role=Role.ASSISTANT, content="ok"),
        ]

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
    assert len(calls[0]) == 0
    assert len(calls[1]) == 2


def test_chat_tool_start_non_serializable_args_still_completes(client):
    class BadArg:
        def __str__(self) -> str:
            raise RuntimeError("cannot stringify")

    async def fake_loop(user_input, history, config, on_tool_start=None, on_token=None, **_kwargs):
        if on_tool_start:
            tc = ToolCall(id="1", name="demo", arguments={"x": BadArg()})
            on_tool_start(tc)
        if on_token:
            on_token("ok")
        return [
            Message(role=Role.USER, content=user_input),
            Message(role=Role.ASSISTANT, content="done"),
        ]

    with patch("elmsley.server.run_agent_loop", new=fake_loop):
        with client.stream("POST", "/chat", json={"message": "hi", "session_id": ""}) as r:
            lines = list(r.iter_lines())

    events = _parse_sse(lines)
    assert "done" in [e["event"] for e in events]


def test_session_reuses_same_lock():
    """Same session_id must map to the same asyncio.Lock (serializes /chat handlers)."""
    from elmsley import server as srv

    srv._sessions.clear()
    sid1, _h1, lock1 = _get_session("", 256)
    sid2, _h2, lock2 = _get_session(sid1, 256)
    assert sid1 == sid2
    assert lock1 is lock2


@pytest.mark.asyncio
async def test_concurrent_chats_serialize_inference():
    """Two parallel /chat requests must not run inference concurrently.

    MLX/Metal aborts the process with an `encodeSignalEvent` assertion when two
    inference calls overlap on the same model. The per-session asyncio.Lock does
    not protect against cross-session concurrency, so a global inference lock is
    required around run_agent_loop. Uses httpx.AsyncClient on a single event
    loop (Starlette's TestClient creates a fresh loop per call, so it can't
    exercise the in-process lock).
    """
    import httpx

    in_flight = 0
    max_in_flight = 0

    async def slow_loop(user_input, history, config, on_token=None, **_kw):
        nonlocal in_flight, max_in_flight
        in_flight += 1
        max_in_flight = max(max_in_flight, in_flight)
        await asyncio.sleep(0.15)
        in_flight -= 1
        if on_token:
            on_token("ok")
        return [
            Message(role=Role.USER, content=user_input),
            Message(role=Role.ASSISTANT, content="ok"),
        ]

    async def fire(client: httpx.AsyncClient, msg: str) -> None:
        async with client.stream(
            "POST", "/chat", json={"message": msg, "session_id": ""}
        ) as r:
            assert r.status_code == 200
            async for _ in r.aiter_lines():
                pass

    with patch("elmsley.server.run_agent_loop", new=slow_loop):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as ac:
            await asyncio.gather(fire(ac, "a"), fire(ac, "b"))

    assert max_in_flight == 1, (
        f"expected serialized inference; observed {max_in_flight} concurrent runs"
    )
