# Elmsley (Elms)

A conscientious, privacy-first AI productivity assistant. "Elmsley" is the formal project name; "Elms" is the in-app name users see.

## Project Goals

Give anyone a personal AI assistant they can start (and stop) using instantly — one that handles tedious tasks (email, calendar, search, browsing) without needing babysitting, and that stays out of the way.

## Architecture

**Backend:** Python (`src/elmsley/` layout)  
**Frontend:** Web chat UI (`src/elmsley/static/index.html`) served by the FastAPI server; Swift (native macOS/iOS) planned long-term  
**Agent framework:** Lightweight custom agent loop with tool calling (no LangChain/LangGraph)  
**Local inference:** MLX (`mlx-lm`) on Apple Silicon; default model `mlx-community/Qwen3-8B-4bit`; cloud API fallback with explicit user opt-in  
**Dependency management:** `uv`

## Product Principles

1. **Privacy-first model selection** — choose the smallest/most local model sufficient for the task. Only route to cloud APIs when local hardware + task complexity requires it.
2. **Minimal action** — Elms only does what was asked. If additional actions are needed to complete a task, it asks before proceeding.
3. **Autonomy levels** — users can configure how much Elms acts independently, per session.
4. **High-stakes escalation** — for medical, financial, or irreversible actions, always ask for explicit confirmation regardless of autonomy settings.
5. **No babysitting** — Elms should complete web/email/calendar tasks autonomously without prompting the user for input mid-task unless truly necessary.

## Roadmap

| Version | Scope |
|---------|-------|
| v1 | Search, web browsing, email, calendar, reminders / to-do list (non-intrusive) |
| v2 | SMS, WhatsApp |
| v3 | Phone calls |
| future | Native macOS/iOS app distribution |

### Interface layers

| Layer | Status |
|-------|--------|
| CLI (`elms`) | Complete |
| Web chat UI (`http://localhost:8000`) | Complete — dark-mode chat with streaming tokens and inline tool pills |
| macOS menu bar | Planned |
| Native macOS/iOS app | Long-term |

## Dev Conventions

- Python for all backend, agent, and orchestration code
- `src/elmsley/` package layout
- Type hints required on all function signatures
- `uv` for dependency management (`pyproject.toml`)
- Async-first where IO is involved
- No LangChain/LangGraph — keep the agent loop thin and explicit
- MLX (`mlx-lm`) for local inference; expose via OpenAI-compatible local server when needed
- Web UI lives in a single `static/index.html` — no build step, no JS framework; vanilla JS + SSE via `fetch()`

## What Not To Do

- Do not add cloud API calls without a local fallback path or explicit user opt-in
- Do not take actions beyond the scope of what the user asked
- Do not add UI chrome or notifications the user didn't request
- Do not store or log conversation content beyond what's needed for the current session unless the user explicitly enables persistence
- Do not pull in heavy frameworks (LangChain, etc.) — keep dependencies minimal and explicit
