# Web UI Implementation Plan

> **For Claude:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task.

**Goal:** Add `elms serve` — a local FastAPI server with a streaming chat SPA that works as a Mac browser UI and on iOS Safari over LAN.

**Architecture:** FastAPI app serves a single-page chat interface and a `/chat` SSE endpoint. The existing `run_agent_loop` is called with streaming callbacks that push tokens and tool events into an asyncio queue, which the SSE generator drains. Session history is stored in memory keyed by a UUID session ID sent to and from the client.

**Tech Stack:** `fastapi`, `uvicorn[standard]`, `sse-starlette`, vanilla JS (no build step), `pytest` + `httpx` for tests.

---

## Task 1: Add web optional dependencies

**Files:**
- Modify: `pyproject.toml`

**Step 1: Add the `web` extras group**

In `pyproject.toml`, add under `[project.optional-dependencies]`:

```toml
web = [
    "fastapi>=0.111",
    "uvicorn[standard]>=0.29",
    "sse-starlette>=2.1",
]
```

**Step 2: Install them**

```bash
uv pip install -e ".[web]"
```

Expected: packages install without error.

**Step 3: Commit**

```bash
git add pyproject.toml
git commit -m "feat: add web optional dependency group"
```

---

## Task 2: Create `src/elmsley/server.py`

**Files:**
- Create: `src/elmsley/server.py`
- Create: `tests/test_server.py`

**Step 1: Write the failing tests**

Create `tests/test_server.py`:

```python
import json
import pytest
from unittest.mock import AsyncMock, patch
from fastapi.testclient import TestClient

from elmsley.server import app
from elmsley.types import Message, Role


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
        # First turn — get session ID
        session_id = None
        with client.stream("POST", "/chat", json={"message": "first", "session_id": ""}) as r:
            lines = list(r.iter_lines())
        events = _parse_sse(lines)
        session_id = next(e["data"] for e in events if e["event"] == "session")

        # Second turn — same session
        with client.stream("POST", "/chat", json={"message": "second", "session_id": session_id}) as r:
            list(r.iter_lines())

    assert len(calls) == 2
    assert len(calls[0]) == 0       # first turn: empty history
    assert len(calls[1]) == 2       # second turn: 2 messages from first turn
```

**Step 2: Run tests to verify they fail**

```bash
pytest tests/test_server.py -v
```

Expected: `ModuleNotFoundError: No module named 'elmsley.server'` or similar — all 4 fail.

**Step 3: Implement `src/elmsley/server.py`**

```python
"""FastAPI web server for the Elms chat UI."""

import asyncio
import json
import time
import uuid
from collections.abc import AsyncGenerator
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import HTMLResponse, JSONResponse
from pydantic import BaseModel
from sse_starlette.sse import EventSourceResponse

from elmsley.agent import run_agent_loop
from elmsley.config import load_config
from elmsley.types import Message, Role, ToolCall, ToolResult

app = FastAPI(title="Elms")

_sessions: dict[str, tuple[list[Message], float]] = {}
_SESSION_TTL = 3600.0  # 1 hour


class ChatRequest(BaseModel):
    message: str
    session_id: str = ""


def _get_session(session_id: str) -> tuple[str, list[Message]]:
    now = time.monotonic()
    expired = [sid for sid, (_, ts) in _sessions.items() if now - ts > _SESSION_TTL]
    for sid in expired:
        del _sessions[sid]

    if session_id and session_id in _sessions:
        history, _ = _sessions[session_id]
        _sessions[session_id] = (history, now)
        return session_id, history

    new_id = uuid.uuid4().hex
    history: list[Message] = []
    _sessions[new_id] = (history, now)
    return new_id, history


@app.get("/")
async def index() -> HTMLResponse:
    html_path = Path(__file__).parent / "static" / "index.html"
    return HTMLResponse(html_path.read_text())


@app.get("/manifest.json")
async def manifest() -> JSONResponse:
    return JSONResponse({
        "name": "Elms",
        "short_name": "Elms",
        "start_url": "/",
        "display": "standalone",
        "background_color": "#ffffff",
        "theme_color": "#1a1a1a",
        "icons": [],
    })


@app.post("/chat")
async def chat(req: ChatRequest) -> EventSourceResponse:
    config = load_config()
    actual_session_id, history = _get_session(req.session_id)
    queue: asyncio.Queue[dict | None] = asyncio.Queue()

    def on_token(token: str) -> None:
        queue.put_nowait({"event": "token", "data": token})

    def on_tool_start(tc: ToolCall) -> None:
        payload = json.dumps({"name": tc.name, "args": tc.arguments})
        queue.put_nowait({"event": "tool_start", "data": payload})

    def on_tool_result(tc: ToolCall, result: ToolResult) -> None:
        preview = result.content[:120] + ("..." if len(result.content) > 120 else "")
        payload = json.dumps({"name": tc.name, "preview": preview})
        queue.put_nowait({"event": "tool_result", "data": payload})

    async def _run() -> None:
        try:
            new_history = await run_agent_loop(
                req.message,
                history=history,
                config=config,
                on_token=on_token,
                on_tool_start=on_tool_start,
                on_tool_result=on_tool_result,
            )
            history.clear()
            history.extend(new_history)
        except Exception as exc:
            queue.put_nowait({"event": "error", "data": str(exc)})
        finally:
            await queue.put(None)

    asyncio.create_task(_run())

    async def _generate() -> AsyncGenerator[dict, None]:
        yield {"event": "session", "data": actual_session_id}
        while True:
            item = await queue.get()
            if item is None:
                yield {"event": "done", "data": ""}
                break
            yield item

    return EventSourceResponse(_generate())
```

**Step 4: Run tests to verify they pass**

```bash
pytest tests/test_server.py -v
```

Expected: all 4 tests PASS.

**Step 5: Commit**

```bash
git add src/elmsley/server.py tests/test_server.py
git commit -m "feat: add FastAPI SSE server with session history"
```

---

## Task 3: Create the chat SPA (`src/elmsley/static/index.html`)

**Files:**
- Create: `src/elmsley/static/index.html`

**Step 1: Invoke the `frontend-design` skill**

Use the `frontend-design` skill (Skill tool) with these requirements:

> Build a single-file chat UI (HTML + inline CSS + inline JS, no build step, no external CDN deps).
>
> **Layout:** Full-height page. Centered column, max-width 720px. Message bubbles: user on the right (accent background), Elms on the left (subtle background). Input bar pinned to the bottom with a textarea (auto-grows) and a Send button.
>
> **SSE streaming:** On submit, POST `/chat` with `{message, session_id}` (session_id persisted in localStorage). Read the SSE response stream. Events:
> - `session` → store `data` as `session_id` in localStorage
> - `token` → append `data` to the current Elms bubble (stream in place)
> - `tool_start` → show a dim collapsible row: `→ toolname(args)` (collapsed by default)
> - `tool_result` → append `↳ preview` under the matching tool row
> - `done` → finalize the bubble, re-enable input
> - `error` → show red error text, re-enable input
>
> **Think blocks:** If a token stream contains `<think>` ... `</think>`, render those chunks in a dimmed, collapsible section (initially collapsed).
>
> **Mobile-ready:** Works in iOS Safari. Add `<meta name="apple-mobile-web-app-capable" content="yes">` and `<link rel="manifest" href="/manifest.json">` so it can be added to the iOS home screen.
>
> **Aesthetic:** Clean, minimal, dark-mode friendly. No generic AI look — something with personality but restrained. Monospace font for Elms messages.

**Step 2: Write file to `src/elmsley/static/index.html`**

Save the generated HTML to `src/elmsley/static/index.html`.

**Step 3: Smoke test manually**

Start the server (see Task 4 first if needed) and open `http://localhost:8080` in a browser. Verify:
- Page loads without console errors
- Sending a message shows streaming tokens
- Tool events render inline
- Works in a narrow viewport (mobile simulation)

**Step 4: Commit**

```bash
git add src/elmsley/static/index.html
git commit -m "feat: add chat SPA (streaming, tool events, PWA-ready)"
```

---

## Task 4: Add `elms serve` subcommand to CLI

**Files:**
- Modify: `src/elmsley/cli.py`

**Step 1: Write the failing test**

Add to `tests/test_server.py` (or a new `tests/test_cli_serve.py`):

```python
def test_serve_subcommand_help():
    """Verify serve subcommand is wired up."""
    import subprocess, sys
    result = subprocess.run(
        [sys.executable, "-m", "elmsley", "serve", "--help"],
        capture_output=True, text=True,
    )
    assert result.returncode == 0
    assert "--port" in result.stdout
    assert "--host" in result.stdout
```

**Step 2: Run test to verify it fails**

```bash
pytest tests/test_cli_serve.py -v
```

Expected: FAIL — `serve` subcommand not found.

**Step 3: Update `cli.py`**

Replace the `main()` function with:

```python
def main() -> None:
    parser = argparse.ArgumentParser(prog="elms", description="Elms — AI assistant")
    subparsers = parser.add_subparsers(dest="subcommand")

    # serve subcommand
    serve_parser = subparsers.add_parser("serve", help="Start the web UI server")
    serve_parser.add_argument("--host", default="127.0.0.1", help="Bind host (use 0.0.0.0 for LAN)")
    serve_parser.add_argument("--port", type=int, default=8080, help="Port to listen on")

    # legacy positional prompt (default subcommand)
    parser.add_argument("prompt", nargs="*", help="Single command to run")
    parser.add_argument("--model", type=str, help="Override model ID")
    parser.add_argument("--autonomy", choices=["low", "medium", "high"], help="Autonomy level")

    args = parser.parse_args()

    config = load_config()
    if hasattr(args, "model") and args.model:
        config.model_id = args.model
    if hasattr(args, "autonomy") and args.autonomy:
        config.autonomy_level = args.autonomy

    if args.subcommand == "serve":
        _run_server(args.host, args.port)
        return

    import sys
    if args.prompt:
        asyncio.run(_single_command(" ".join(args.prompt), config))
    elif not sys.stdin.isatty():
        asyncio.run(_single_command(sys.stdin.read().strip(), config))
    else:
        asyncio.run(_repl(config))


def _run_server(host: str, port: int) -> None:
    try:
        import uvicorn
    except ImportError:
        print("Web dependencies not installed. Run: uv pip install -e '.[web]'")
        raise SystemExit(1)

    from elmsley.server import app

    print(f"Elms web UI running at http://{host}:{port}")
    if host == "0.0.0.0":
        import socket
        local_ip = socket.gethostbyname(socket.gethostname())
        print(f"  Local network (iOS): http://{local_ip}:{port}")
    uvicorn.run(app, host=host, port=port)
```

**Step 4: Run test to verify it passes**

```bash
pytest tests/test_cli_serve.py -v
```

Expected: PASS.

**Step 5: Commit**

```bash
git add src/elmsley/cli.py
git commit -m "feat: add elms serve subcommand"
```

---

## Task 5: End-to-end smoke test and lint

**Step 1: Run all tests**

```bash
pytest -v
```

Expected: all tests pass.

**Step 2: Run linter**

```bash
ruff check src/ tests/
```

Fix any issues reported, then:

```bash
ruff check src/ tests/
```

Expected: no output (clean).

**Step 3: Final commit (if any lint fixes)**

```bash
git add -p
git commit -m "fix: lint cleanup for web UI feature"
```
