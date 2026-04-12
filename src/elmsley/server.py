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
from elmsley.types import Message, ToolCall, ToolResult

app = FastAPI(title="Elms")

_sessions: dict[str, tuple[list[Message], float]] = {}
_SESSION_TTL = 3600.0  # 1 hour
_pending_confirms: dict[str, "asyncio.Future[bool]"] = {}


class ChatRequest(BaseModel):
    message: str
    session_id: str = ""


class ConfirmRequest(BaseModel):
    accept: bool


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
        "background_color": "#151515",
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

    async def confirm_callback(tc: ToolCall) -> bool:
        payload = json.dumps({"name": tc.name, "args": tc.arguments})
        queue.put_nowait({"event": "confirm_request", "data": payload})
        future: asyncio.Future[bool] = asyncio.get_running_loop().create_future()
        _pending_confirms[actual_session_id] = future
        try:
            return await asyncio.wait_for(future, timeout=120.0)
        except asyncio.TimeoutError:
            _pending_confirms.pop(actual_session_id, None)
            return False

    async def _run() -> None:
        try:
            new_history = await run_agent_loop(
                req.message,
                history=history,
                config=config,
                confirm_callback=confirm_callback,
                on_token=on_token,
                on_tool_start=on_tool_start,
                on_tool_result=on_tool_result,
            )
            history.clear()
            history.extend(new_history)
        except Exception as exc:
            queue.put_nowait({"event": "error", "data": str(exc)})
        finally:
            _pending_confirms.pop(actual_session_id, None)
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


@app.post("/confirm/{session_id}")
async def confirm(session_id: str, req: ConfirmRequest) -> JSONResponse:
    future = _pending_confirms.pop(session_id, None)
    if future is None or future.done():
        return JSONResponse({"error": "no pending confirmation"}, status_code=404)
    future.set_result(req.accept)
    return JSONResponse({"ok": True})
