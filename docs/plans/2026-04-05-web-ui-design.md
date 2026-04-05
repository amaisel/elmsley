# Web UI Design (Mac + iOS)

**Date:** 2026-04-05
**Scope:** Local web UI served by the Python backend — covers "UI for Mac" and "iOS version" backlog items

---

## Problem

Elms is CLI-only. There is no graphical interface for Mac users and no path to iOS without native Swift development.

## Chosen Approach

A local FastAPI web server with a single-page chat UI, served from `elms serve`. The same URL is accessible on iOS via Safari over local WiFi, satisfying both backlog items without requiring Swift or a build pipeline.

---

## Architecture

```
elms serve
    └── FastAPI app (uvicorn)
            ├── GET  /           → serves chat SPA (single HTML file)
            ├── POST /chat       → SSE stream (token, tool_start, tool_result, done, error events)
            └── GET  /static/*   → JS/CSS assets (if split out)

            calls run_agent_loop() with streaming callbacks
            per-session history stored in memory (dict keyed by session ID cookie)
```

Transport: Server-Sent Events (SSE). One-directional, streaming-friendly, natively supported in all modern browsers including iOS Safari. No WebSocket upgrade needed.

---

## Server (`src/elmsley/server.py`)

FastAPI app with:

- `POST /chat` — body: `{"message": str, "session_id": str}`. Calls `run_agent_loop` with callbacks that yield SSE events:
  - `event: token` — streamed text chunk
  - `event: tool_start` — tool name + args
  - `event: tool_result` — tool output preview
  - `event: done` — signals end of turn
  - `event: error` — error message
- `GET /` — returns the SPA HTML
- `GET /manifest.json` — PWA manifest for iOS "Add to Home Screen"

Session history is stored in an in-process `dict[str, list[Message]]`. Sessions expire after 1 hour of inactivity.

### CLI integration

New `serve` subcommand added to `cli.py`:

```
elms serve [--host HOST] [--port PORT]
```

Defaults: `host=127.0.0.1`, `port=8080`. Pass `--host 0.0.0.0` to expose on LAN for iOS access.

### Dependencies (optional group `web`)

```toml
[project.optional-dependencies]
web = ["fastapi>=0.111", "uvicorn[standard]>=0.29", "sse-starlette>=2.1"]
```

---

## Frontend (chat SPA)

Single `index.html` (inline JS, no build step). Styled via the `frontend-design` skill.

**Layout:**
- Full-height chat column, centered, max-width ~720px
- Message bubbles: user on the right, Elms on the left
- Input bar pinned to the bottom

**Streaming behavior:**
- Tokens append character-by-character as SSE `token` events arrive
- Think-block content (`<think>...</think>`) rendered dimmed, collapsible
- Tool calls shown as inline collapsible indicators mirroring the CLI's `→` / `↳` style

**Mobile:**
- Responsive layout — works in iOS Safari
- PWA manifest + `apple-mobile-web-app-capable` meta tag so it can be added to the iOS home screen

---

## What's Out of Scope

- Authentication / access control (LAN-only, trusted network assumed)
- Conversation persistence across server restarts
- File upload / attachment UI
- Multi-user support
