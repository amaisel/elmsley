import asyncio
import json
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
    srv._pending_confirms.clear()
    yield
    srv._sessions.clear()
    srv._pending_confirms.clear()


@pytest.fixture()
def confirm_env(monkeypatch):
    """Factory: isolate confirmation tests from config/env state."""
    from elmsley import server as srv
    from elmsley.config import ElmsleyConfig

    original = srv._config

    def _apply(*, autonomy: str = "medium", auto_confirm: str | None = None):
        if auto_confirm is None:
            monkeypatch.delenv("ELMSLEY_WEB_AUTO_CONFIRM", raising=False)
        else:
            monkeypatch.setenv("ELMSLEY_WEB_AUTO_CONFIRM", auto_confirm)
        srv.configure(ElmsleyConfig(autonomy_level=autonomy))
        return srv

    yield _apply
    srv._config = original


async def _consume_sse_lines(client, body: dict) -> list[str]:
    async with client.stream("POST", "/chat", json=body) as r:
        assert r.status_code == 200
        return [line async for line in r.aiter_lines()]


async def _wait_for_pending_confirm(srv, session_id: str, *, timeout: float = 5.0) -> None:
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    while loop.time() < deadline:
        if session_id in srv._pending_confirms:
            return
        await asyncio.sleep(0.01)
    raise AssertionError("pending confirmation was not registered")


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


@pytest.mark.asyncio
async def test_confirm_flow_accept_resolves_callback(confirm_env):
    """Server emits confirm_request, then resumes confirm_callback with True."""
    import httpx

    srv = confirm_env()
    session_id, _history, _lock = srv._get_session("", 256)
    decision: dict = {}

    async def fake_loop(user_input, history, config, confirm_callback=None, on_token=None, **_kw):
        tc = ToolCall(id="t1", name="send_email", arguments={"to": "x@y.com"})
        if confirm_callback:
            accepted, fallback = await confirm_callback(tc)
            decision["accepted"] = accepted
            decision["fallback"] = fallback
        if on_token:
            on_token("done")
        return [
            Message(role=Role.USER, content=user_input),
            Message(role=Role.ASSISTANT, content="done"),
        ]

    async def poster_task(client: httpx.AsyncClient) -> None:
        await _wait_for_pending_confirm(srv, session_id)
        r = await client.post(f"/confirm/{session_id}", json={"accept": True})
        assert r.status_code == 200
        assert r.json() == {"ok": True}

    with patch("elmsley.server.run_agent_loop", new=fake_loop):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as ac:
            lines, _ = await asyncio.wait_for(
                asyncio.gather(
                    _consume_sse_lines(ac, {"message": "send it", "session_id": session_id}),
                    poster_task(ac),
                ),
                timeout=10,
            )

    events = _parse_sse(lines)
    confirm_events = [e for e in events if e["event"] == "confirm_request"]
    assert decision == {"accepted": True, "fallback": None}
    assert json.loads(confirm_events[0]["data"]) == {
        "name": "send_email",
        "args": {"to": "x@y.com"},
    }


@pytest.mark.asyncio
async def test_confirm_flow_decline_resolves_false(confirm_env):
    """POST /confirm with accept=false makes confirm_callback return False."""
    import httpx

    srv = confirm_env()
    session_id, _history, _lock = srv._get_session("", 256)
    decision: dict = {}

    async def fake_loop(user_input, history, config, confirm_callback=None, **_kw):
        tc = ToolCall(id="t1", name="send_email", arguments={"to": "x@y.com"})
        if confirm_callback:
            accepted, fallback = await confirm_callback(tc)
            decision["accepted"] = accepted
            decision["fallback"] = fallback
        return [
            Message(role=Role.USER, content=user_input),
            Message(role=Role.ASSISTANT, content="ok"),
        ]

    async def poster_task(client: httpx.AsyncClient) -> None:
        await _wait_for_pending_confirm(srv, session_id)
        r = await client.post(f"/confirm/{session_id}", json={"accept": False})
        assert r.status_code == 200

    with patch("elmsley.server.run_agent_loop", new=fake_loop):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as ac:
            await asyncio.wait_for(
                asyncio.gather(
                    _consume_sse_lines(ac, {"message": "go", "session_id": session_id}),
                    poster_task(ac),
                ),
                timeout=10,
            )

    assert decision == {"accepted": False, "fallback": None}


@pytest.mark.asyncio
async def test_confirm_flow_timeout_treated_as_decline(confirm_env, monkeypatch):
    """If the user never POSTs /confirm, the server times out and returns False."""
    import httpx

    srv = confirm_env()
    monkeypatch.setattr(srv, "_CONFIRM_TIMEOUT_S", 0.2)
    decision: dict = {}

    async def fake_loop(user_input, history, config, confirm_callback=None, **_kw):
        tc = ToolCall(id="t1", name="send_email", arguments={"to": "x@y.com"})
        if confirm_callback:
            accepted, _fallback = await confirm_callback(tc)
            decision["accepted"] = accepted
        return [
            Message(role=Role.USER, content=user_input),
            Message(role=Role.ASSISTANT, content="timed"),
        ]

    with patch("elmsley.server.run_agent_loop", new=fake_loop):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as ac:
            lines = await asyncio.wait_for(
                _consume_sse_lines(ac, {"message": "go", "session_id": ""}),
                timeout=5,
            )

    events = _parse_sse(lines)
    assert decision == {"accepted": False}
    assert "confirm_request" in [e["event"] for e in events]


def test_confirm_unknown_session_returns_404(client):
    r = client.post("/confirm/nonexistent-session-id", json={"accept": True})
    assert r.status_code == 404
    assert r.json() == {"error": "no pending confirmation"}


@pytest.mark.asyncio
async def test_autonomy_high_skips_confirm_request_CHARACTERIZATION(confirm_env):
    """CHARACTERIZATION TEST: locks in known-wrong high-autonomy behavior.

    At autonomy=high the server's confirm_callback returns True immediately and
    never emits a confirm_request event, even for send_email. This contradicts
    CLAUDE.md product principle #4. When the high-stakes carve-out lands, this
    test should fail; update it to assert the new behavior then.
    """
    import httpx

    confirm_env(autonomy="high")
    decision: dict = {}

    async def fake_loop(user_input, history, config, confirm_callback=None, **_kw):
        tc = ToolCall(id="t1", name="send_email", arguments={"to": "x@y.com"})
        if confirm_callback:
            accepted, _fallback = await confirm_callback(tc)
            decision["accepted"] = accepted
        return [
            Message(role=Role.USER, content=user_input),
            Message(role=Role.ASSISTANT, content="ok"),
        ]

    with patch("elmsley.server.run_agent_loop", new=fake_loop):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as ac:
            lines = await asyncio.wait_for(
                _consume_sse_lines(ac, {"message": "go", "session_id": ""}),
                timeout=5,
            )

    events_seen = [e["event"] for e in _parse_sse(lines)]
    assert decision == {"accepted": True}
    assert "confirm_request" not in events_seen


@pytest.mark.asyncio
async def test_env_auto_confirm_skips_confirm_request(confirm_env):
    """ELMSLEY_WEB_AUTO_CONFIRM=1 short-circuits confirmation at medium autonomy."""
    import httpx

    confirm_env(autonomy="medium", auto_confirm="1")
    decision: dict = {}

    async def fake_loop(user_input, history, config, confirm_callback=None, **_kw):
        tc = ToolCall(id="t1", name="send_email", arguments={"to": "x@y.com"})
        if confirm_callback:
            accepted, _fallback = await confirm_callback(tc)
            decision["accepted"] = accepted
        return [
            Message(role=Role.USER, content=user_input),
            Message(role=Role.ASSISTANT, content="ok"),
        ]

    with patch("elmsley.server.run_agent_loop", new=fake_loop):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as ac:
            lines = await asyncio.wait_for(
                _consume_sse_lines(ac, {"message": "go", "session_id": ""}),
                timeout=5,
            )

    events_seen = [e["event"] for e in _parse_sse(lines)]
    assert decision == {"accepted": True}
    assert "confirm_request" not in events_seen
