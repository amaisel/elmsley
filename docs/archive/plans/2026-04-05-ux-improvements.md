# UX Improvements Implementation Plan

> **For Claude:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task.

**Goal:** When a tool action is declined, Elms asks the user how to proceed; the CLI output is easier to read with color coding and visual separators.

**Architecture:** Two independent changes — (1) move confirmation logic from `_execute_tool_call` into `run_agent_loop` so declines can inject a follow-up user message into history, and (2) add ANSI color constants and update display functions in `cli.py`.

**Tech Stack:** Python stdlib only — no new dependencies.

---

### Task 1: Update `_confirm_prompt` to return fallback input

**Files:**
- Modify: `src/elmsley/cli.py`
- Test: `tests/test_cli.py`

**Step 1: Write the failing tests**

Add to `tests/test_cli.py`:

```python
import asyncio
import pytest
from elmsley.cli import _confirm_prompt
from elmsley.types import ToolCall


def test_confirm_prompt_yes(monkeypatch):
    monkeypatch.setattr("builtins.input", lambda _: "y")
    tc = ToolCall(id="x", name="send_email", arguments={"to": "a@b.com"})
    confirmed, fallback = asyncio.run(_confirm_prompt(tc))
    assert confirmed is True
    assert fallback is None


def test_confirm_prompt_no_with_fallback(monkeypatch):
    inputs = iter(["n", "draft it instead"])
    monkeypatch.setattr("builtins.input", lambda _: next(inputs))
    tc = ToolCall(id="x", name="send_email", arguments={"to": "a@b.com"})
    confirmed, fallback = asyncio.run(_confirm_prompt(tc))
    assert confirmed is False
    assert fallback == "draft it instead"


def test_confirm_prompt_no_empty_fallback(monkeypatch):
    inputs = iter(["n", ""])
    monkeypatch.setattr("builtins.input", lambda _: next(inputs))
    tc = ToolCall(id="x", name="send_email", arguments={})
    confirmed, fallback = asyncio.run(_confirm_prompt(tc))
    assert confirmed is False
    assert fallback is None
```

**Step 2: Run tests to verify they fail**

```bash
uv run pytest tests/test_cli.py::test_confirm_prompt_yes tests/test_cli.py::test_confirm_prompt_no_with_fallback tests/test_cli.py::test_confirm_prompt_no_empty_fallback -v
```

Expected: FAIL — `_confirm_prompt` currently returns `bool`, not `tuple`.

**Step 3: Update `_confirm_prompt` in `src/elmsley/cli.py`**

Replace the existing `_confirm_prompt` function:

```python
async def _confirm_prompt(tc: ToolCall) -> tuple[bool, str | None]:
    args_str = ", ".join(f"{k}={v!r}" for k, v in tc.arguments.items())
    response = input(f"\nElms wants to call {tc.name}({args_str}). Allow? [y/N] ").strip().lower()
    if response in ("y", "yes"):
        return True, None
    fallback = input("What would you like Elms to do instead? ").strip()
    return False, fallback or None
```

**Step 4: Run tests to verify they pass**

```bash
uv run pytest tests/test_cli.py::test_confirm_prompt_yes tests/test_cli.py::test_confirm_prompt_no_with_fallback tests/test_cli.py::test_confirm_prompt_no_empty_fallback -v
```

Expected: PASS

**Step 5: Commit**

```bash
git add tests/test_cli.py src/elmsley/cli.py
git commit -m "feat: confirm prompt returns fallback input on decline"
```

---

### Task 2: Handle declines in `run_agent_loop`

**Files:**
- Modify: `src/elmsley/agent.py`
- Test: `tests/test_agent.py`

**Step 1: Write the failing tests**

Add to `tests/test_agent.py`:

```python
async def test_declined_tool_injects_user_message(mock_generate, config):
    """On decline with fallback, agent receives a user message with context."""
    from elmsley.config import ElmsleyConfig
    config = ElmsleyConfig(autonomy_level="medium")
    mock_generate(
        Message(
            role=Role.ASSISTANT,
            content="",
            tool_calls=[ToolCall(id="abc", name="send_email", arguments={"to": "x@y.com"})],
        ),
        Message(role=Role.ASSISTANT, content="Got it, drafting instead."),
    )

    async def deny_with_fallback(tc: ToolCall) -> tuple[bool, str | None]:
        return False, "Please draft it instead."

    messages = await run_agent_loop(
        "send an email",
        config=config,
        confirm_callback=deny_with_fallback,
    )
    user_msgs = [m for m in messages if m.role == Role.USER]
    assert any("I declined send_email" in m.content and "Please draft it instead." in m.content for m in user_msgs)


async def test_declined_tool_no_fallback_no_user_message(mock_generate, config):
    """On decline with no fallback, no extra user message is injected."""
    from elmsley.config import ElmsleyConfig
    config = ElmsleyConfig(autonomy_level="medium")
    mock_generate(
        Message(
            role=Role.ASSISTANT,
            content="",
            tool_calls=[ToolCall(id="abc", name="send_email", arguments={})],
        ),
        Message(role=Role.ASSISTANT, content="OK."),
    )

    async def deny_no_fallback(tc: ToolCall) -> tuple[bool, str | None]:
        return False, None

    messages = await run_agent_loop(
        "send email",
        config=config,
        confirm_callback=deny_no_fallback,
    )
    tool_msgs = [m for m in messages if m.role == Role.TOOL]
    assert any("declined" in m.content for m in tool_msgs)
    injected = [m for m in messages if m.role == Role.USER and "I declined" in m.content]
    assert len(injected) == 0
```

**Step 2: Run tests to verify they fail**

```bash
uv run pytest tests/test_agent.py::test_declined_tool_injects_user_message tests/test_agent.py::test_declined_tool_no_fallback_no_user_message -v
```

Expected: FAIL — current callback returns `bool`, not `tuple`.

**Step 3: Refactor `agent.py`**

Move confirmation logic from `_execute_tool_call` into the loop in `run_agent_loop`. Make these changes:

**a) Update the type annotation on `run_agent_loop`'s `confirm_callback` parameter:**

```python
confirm_callback: Callable[[ToolCall], Awaitable[tuple[bool, str | None]]] | None = None,
```

**b) Replace the `for tc in response.tool_calls:` block in `run_agent_loop`:**

```python
        for tc in response.tool_calls:
            if on_tool_start:
                on_tool_start(tc)

            if _requires_confirmation(tc, config) and confirm_callback:
                confirmed, fallback_input = await confirm_callback(tc)
                if not confirmed:
                    declined_result = ToolResult(
                        tool_call_id=tc.id,
                        content="Action declined by user.",
                        is_error=True,
                    )
                    if on_tool_result:
                        on_tool_result(tc, declined_result)
                    messages.append(Message(
                        role=Role.TOOL,
                        content=declined_result.content,
                        tool_call_id=declined_result.tool_call_id,
                    ))
                    if fallback_input:
                        messages.append(Message(
                            role=Role.USER,
                            content=f"I declined {tc.name}. {fallback_input}",
                        ))
                    continue

            result = await _execute_tool_call(tc, config)
            if on_tool_result:
                on_tool_result(tc, result)
            messages.append(Message(
                role=Role.TOOL,
                content=result.content,
                tool_call_id=result.tool_call_id,
            ))
```

**c) Simplify `_execute_tool_call` — remove `confirm_callback` parameter entirely:**

```python
async def _execute_tool_call(
    tc: ToolCall,
    config: ElmsleyConfig,
) -> ToolResult:
    tool = get_tool(tc.name)
    if tool is None:
        return ToolResult(
            tool_call_id=tc.id,
            content=f"Error: Unknown tool '{tc.name}'",
            is_error=True,
        )
    try:
        result_text = await tool.execute(**tc.arguments)
        return ToolResult(tool_call_id=tc.id, content=result_text)
    except Exception as e:
        return ToolResult(
            tool_call_id=tc.id,
            content=f"Error executing {tc.name}: {e}",
            is_error=True,
        )
```

**Step 4: Run all agent tests**

```bash
uv run pytest tests/test_agent.py -v
```

Expected: all PASS

**Step 5: Commit**

```bash
git add src/elmsley/agent.py tests/test_agent.py
git commit -m "feat: inject user message into history when tool call is declined"
```

---

### Task 3: CLI color coding and readability

**Files:**
- Modify: `src/elmsley/cli.py`

No new tests needed — ANSI output is not unit-testable in a meaningful way. Manual verification is sufficient (see Step 3).

**Step 1: Add ANSI color constants at the top of `cli.py`**

Replace the existing ANSI constants block (currently just `_DIM` and `_RESET`) with:

```python
_DIM   = "\033[2m"
_RESET = "\033[0m"
_CYAN  = "\033[36m"
_GREEN = "\033[32m"
_RED   = "\033[31m"
_BOLD  = "\033[1m"
_RULE  = f"{_DIM}{'─' * 40}{_RESET}"
```

**Step 2: Update display functions and prompts**

Replace `_on_tool_start`:

```python
def _on_tool_start(tc: ToolCall) -> None:
    args_str = ", ".join(f"{k}={v!r}" for k, v in tc.arguments.items())
    print(f"\n{_CYAN}→ {tc.name}({args_str}){_RESET}", flush=True)
```

Replace `_on_tool_result`:

```python
def _on_tool_result(tc: ToolCall, result: ToolResult) -> None:
    preview = result.content[:200] + ("..." if len(result.content) > 200 else "")
    if result.is_error:
        print(f"  {_RED}↳ [error] {preview}{_RESET}", flush=True)
    else:
        print(f"  {_GREEN}↳ {preview}{_RESET}", flush=True)
```

In `_single_command`, replace the `print("elms> ", ...)` line with:

```python
    print(f"\n{_RULE}\n{_BOLD}elms>{_RESET} ", end="", flush=True)
```

In `_repl`, replace the `print("\nelms> ", ...)` line with:

```python
        print(f"\n{_RULE}\n{_BOLD}elms>{_RESET} ", end="", flush=True)
```

**Step 3: Manually verify**

Run the REPL and check:
- Tool calls appear in cyan
- Tool results appear in green (or red with `[error]` prefix on failure)
- A dim rule appears before each `elms>` response
- `elms>` is bold
- Think blocks remain dim

```bash
uv run elms "what time is it in Tokyo?"
```

**Step 4: Run full test suite to confirm no regressions**

```bash
uv run pytest -v
```

Expected: all existing tests PASS

**Step 5: Commit**

```bash
git add src/elmsley/cli.py
git commit -m "feat: color-coded CLI output with turn separators"
```
