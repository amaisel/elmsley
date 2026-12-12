"""FastAPI web server for the Elms chat UI."""

import asyncio
import json
import logging
import os
import time
import uuid
import weakref
from collections.abc import AsyncGenerator
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import HTMLResponse, JSONResponse
from pydantic import BaseModel
from sse_starlette.sse import EventSourceResponse

from elmsley.agent import is_high_stakes, run_agent_loop
from elmsley.config import ElmsleyConfig, load_config
from elmsley.types import Message, ToolCall, ToolResult

logger = logging.getLogger("elmsley.server")

app = FastAPI(title="Elms")

_config: ElmsleyConfig | None = None


def configure(config: ElmsleyConfig) -> None:
    global _config
    _config = config


# NOTE: In-memory session store — single-worker only.
# Multi-worker deployments (uvicorn --workers N) would need a shared store.
# Each entry: (history, last_touch_monotonic, lock)
_sessions: dict[str, tuple[list[Message], float, asyncio.Lock]] = {}
_SESSION_TTL = 3600.0  # 1 hour
_CONFIRM_TIMEOUT_S = 120.0  # how long POST /confirm may take before treating as declined
_pending_confirms: dict[tuple[str, str], asyncio.Future[bool]] = {}

# Global inference lock: MLX/Metal aborts the process with an
# `encodeSignalEvent: with uncommitted encoder` assertion when two stream_generate
# calls overlap on the same model. The per-session lock above only serializes
# within one session; this serializes across all sessions/tabs. Keyed by loop so
# tests with multiple event loops don't deadlock on a stale lock.
_inference_locks: "weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, asyncio.Lock]" = (
    weakref.WeakKeyDictionary()
)


def _get_inference_lock() -> asyncio.Lock:
    loop = asyncio.get_running_loop()
    lock = _inference_locks.get(loop)
    if lock is None:
        lock = asyncio.Lock()
        _inference_locks[loop] = lock
    return lock


class ChatRequest(BaseModel):
    message: str
    session_id: str = ""


class ConfirmRequest(BaseModel):
    confirmation_id: str
    accept: bool


def _sse_json_dumps(payload: dict) -> str:
    try:
        return json.dumps(payload, default=str)
    except Exception:
        return json.dumps({"error": "payload could not be serialized", "fallback": True})


def _get_session(
    session_id: str,
    max_sessions: int,
) -> tuple[str, list[Message], asyncio.Lock]:
    now = time.monotonic()
    expired = [sid for sid, (_, ts, _) in _sessions.items() if now - ts > _SESSION_TTL]
    for sid in expired:
        del _sessions[sid]
        logger.debug("session ttl evicted: %s", sid[:8])

    if session_id and session_id in _sessions:
        history, _, lock = _sessions[session_id]
        _sessions[session_id] = (history, now, lock)
        return session_id, history, lock

    while len(_sessions) >= max_sessions:
        oldest_sid = min(_sessions, key=lambda s: _sessions[s][1])
        del _sessions[oldest_sid]
        logger.info("session store full: evicted LRU session %s", oldest_sid[:8])

    new_id = uuid.uuid4().hex
    history: list[Message] = []
    lock = asyncio.Lock()
    _sessions[new_id] = (history, now, lock)
    return new_id, history, lock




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
        "background_color": "#0e0e0e",
        "theme_color": "#1a1a1a",
        "icons": [],
    })


@app.post("/chat")
async def chat(req: ChatRequest) -> EventSourceResponse:
    config = _config if _config is not None else load_config()
    request_id = uuid.uuid4().hex[:12]
    actual_session_id, history, session_lock = _get_session(req.session_id, config.max_sessions)
    queue: asyncio.Queue[dict | None] = asyncio.Queue()

    logger.info(
        "chat request_id=%s session=%s",
        request_id,
        actual_session_id[:8],
    )

    # on_token is invoked from MLX stream_generate inside asyncio.to_thread — must not call
    # Queue.put_nowait from that worker thread (not thread-safe; can crash the event loop).
    loop = asyncio.get_running_loop()

    def on_token(token: str) -> None:
        item = {"event": "token", "data": token}
        try:
            running = asyncio.get_running_loop()
        except RuntimeError:
            running = None
        if running is loop:
            queue.put_nowait(item)
        else:
            loop.call_soon_threadsafe(queue.put_nowait, item)

    def on_tool_start(tc: ToolCall) -> None:
        payload = _sse_json_dumps({"name": tc.name, "args": tc.arguments})
        queue.put_nowait({"event": "tool_start", "data": payload})

    def on_tool_result(tc: ToolCall, result: ToolResult) -> None:
        preview = result.content[:120] + ("..." if len(result.content) > 120 else "")
        payload = _sse_json_dumps({"name": tc.name, "preview": preview})
        queue.put_nowait({"event": "tool_result", "data": payload})

    async def confirm_callback(tc: ToolCall) -> tuple[bool, str | None]:
        env = os.environ.get("ELMSLEY_WEB_AUTO_CONFIRM", "").strip().lower()
        auto = config.autonomy_level == "high" or (
            config.autonomy_level == "medium" and env in ("1", "true", "yes")
        )
        if auto and not is_high_stakes(tc):
            return True, None
        # One ID per card. A stale decision must never settle the next call,
        # even if two calls have the same model-provided ID.
        confirmation_id = uuid.uuid4().hex
        key = (actual_session_id, confirmation_id)
        payload = _sse_json_dumps({
            "name": tc.name, "args": tc.arguments, "confirmation_id": confirmation_id,
        })
        future: asyncio.Future[bool] = asyncio.get_running_loop().create_future()
        _pending_confirms[key] = future
        queue.put_nowait({"event": "confirm_request", "data": payload})
        try:
            accepted = await asyncio.wait_for(future, timeout=_CONFIRM_TIMEOUT_S)
            return accepted, None
        except TimeoutError:
            return False, None
        finally:
            _pending_confirms.pop(key, None)

    def on_model_load_start() -> None:
        queue.put_nowait({
            "event": "status",
            "data": _sse_json_dumps({"phase": "loading_model", "request_id": request_id}),
        })

    async def _run() -> None:
        async with session_lock, _get_inference_lock():
            try:
                queue.put_nowait({
                    "event": "status",
                    "data": _sse_json_dumps({"phase": "processing", "request_id": request_id}),
                })
                new_history = await run_agent_loop(
                    req.message,
                    history=history,
                    config=config,
                    confirm_callback=confirm_callback,
                    on_token=on_token,
                    on_tool_start=on_tool_start,
                    on_tool_result=on_tool_result,
                    on_model_load_start=on_model_load_start,
                )
                history.clear()
                history.extend(new_history)
            except Exception as exc:
                logger.exception("chat failed request_id=%s", request_id)
                queue.put_nowait({"event": "error", "data": str(exc)})
            finally:
                await queue.put(None)

    asyncio.create_task(_run())

    async def _generate() -> AsyncGenerator[dict, None]:
        yield {"event": "session", "data": actual_session_id}
        yield {
            "event": "status",
            "data": _sse_json_dumps({"phase": "connected", "request_id": request_id}),
        }
        while True:
            item = await queue.get()
            if item is None:
                if os.environ.get("ELMSLEY_DEBUG_SSE", "").strip().lower() in ("1", "true", "yes"):
                    logger.info("sse request_id=%s event=done", request_id)
                yield {"event": "done", "data": ""}
                break
            if os.environ.get("ELMSLEY_DEBUG_SSE", "").strip().lower() in ("1", "true", "yes"):
                ev = item.get("event") if isinstance(item, dict) else None
                dlen = len(item.get("data", "")) if isinstance(item, dict) else 0
                logger.info("sse request_id=%s event=%s data_len=%s", request_id, ev, dlen)
            yield item

    return EventSourceResponse(_generate())


@app.post("/confirm/{session_id}")
async def confirm(session_id: str, req: ConfirmRequest) -> JSONResponse:
    future = _pending_confirms.pop((session_id, req.confirmation_id), None)
    if future is None or future.done():
        return JSONResponse({"error": "no pending confirmation"}, status_code=404)
    future.set_result(req.accept)
    return JSONResponse({"ok": True})
