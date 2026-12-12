# UX Improvements Design

**Date:** 2026-04-05  
**Scope:** Rejection handling + CLI readability

---

## 1. Rejection Handling

### Problem

When a user declines a tool call, the agent receives a generic error result and has no instruction to ask the user how to proceed. It may silently move on or attempt a different approach without acknowledging the rejection.

### Design

When a tool call is declined, the CLI immediately prompts the user:

```
Elms wants to call send_email(...). Allow? [y/N] n
What would you like Elms to do instead? >
```

The user's response is injected into the conversation history as a `USER` message:

```
I declined send_email. <user's response>
```

The agent loop re-enters with this enriched history. Elms now has full context — what was declined and what the user wants instead — and continues naturally.

### Changes

**`cli.py` — `_confirm_prompt`**  
Returns `tuple[bool, str | None]` instead of `bool`. On rejection, prompts for fallback input and returns it alongside `False`.

**`agent.py` — `run_agent_loop`**  
The confirm callback signature changes to `Callable[[ToolCall], Awaitable[tuple[bool, str | None]]]`. On a declined tool call:
- Append a short `ToolResult` with content `"Action declined by user."` (no directive — the user message carries context)
- Append a `USER` message: `"I declined {tool_name}. {fallback_input}"`
- Continue the loop — the model responds to the user message

No changes to `types.py` or the tool implementations.

---

## 2. CLI Readability

### Problem

Tool activity and model responses are visually indistinct. Errors look the same as success. The turn boundary between tool work and the final answer is unclear.

### Design

Three targeted changes to `cli.py`:

**Color coding (ANSI escape codes, no new deps):**
- Tool calls (`→ tool_name(...)`): cyan
- Tool results (`↳ ...`): green on success, red + `[error]` prefix on failure
- `elms>` label: bold
- Think blocks: dim (already implemented)

**Turn separator:**  
A dim horizontal rule printed before each `elms>` response, visually separating tool activity from the final answer:
```
──────────────────────────────
elms> Here's what I found...
```

**Result preview length:** 120 → 200 chars.

### Changes

**`cli.py`** — update `_on_tool_start`, `_on_tool_result`, `_on_token`, `_repl`, and `_single_command` with ANSI codes and the turn separator. No other files changed.

---

## Out of Scope

- Retry logic on tool errors
- Structured logging
- Any new tools or capabilities
