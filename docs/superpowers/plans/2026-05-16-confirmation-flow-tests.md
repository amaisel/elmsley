# Server Confirm-Flow Contract Tests Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Lock down the **server-side** tool-confirmation contract (`/chat` → `confirm_request` SSE event → `POST /confirm/{sid}` → `confirm_callback` resolves → agent continues) plus the bypass/edge corners (timeout, 404, autonomy=high bypass, env-var bypass).

**Scope — read this before assuming what these tests protect:** Every test mocks `elmsley.server.run_agent_loop` wholesale. That means these tests exercise the server's `confirm_callback` plumbing (queue event → future → `/confirm` POST → timeout fallback) and the env/autonomy short-circuits. They do **not** exercise (a) the SPA JavaScript that consumes `confirm_request` and POSTs `/confirm` — which is the layer that was dead code until `b8d6f8e`, or (b) the agent's `_requires_confirmation` decision about *whether* to call `confirm_callback`. These tests would not have caught the original SPA bug; they prevent silent regression of the **server contract** that the SPA depends on. A separate SPA/agent-level test is listed in Follow-Up.

**Architecture:** All tests live in `tests/test_server.py` using `httpx.AsyncClient` + `httpx.ASGITransport` on a single event loop. (Starlette's `TestClient` can't share state across two concurrent streams — already proven by `test_concurrent_chats_serialize_inference`.) Each test patches `elmsley.server.run_agent_loop` with a fake that invokes the server-provided `confirm_callback` with a known `ToolCall`.

**Important deadlock note:** `httpx.ASGITransport` buffers the SSE response body until the ASGI app finishes; it does **not** expose `confirm_request` lines to `aiter_lines()` while `confirm_callback` is still awaiting `/confirm`. A test that waits for streamed `confirm_request` before POSTing `/confirm` deadlocks: the stream waits for confirmation, and the poster waits for the stream. The implemented tests avoid this by pre-creating a session, posting `/confirm/{sid}` once `srv._pending_confirms[sid]` exists, and then parsing the fully buffered SSE lines after the stream completes to assert that `confirm_request` was emitted.

**Tech Stack:** pytest-asyncio (already in deps), httpx.AsyncClient + ASGITransport (already used in one test), `elmsley.server.configure()` for deterministic config injection.

---

## File Structure

| File | Role |
|------|------|
| Modify: `src/elmsley/server.py` (near `_SESSION_TTL`, ~line 38) | Extract `_CONFIRM_TIMEOUT_S = 120.0` module constant (currently hardcoded `timeout=120.0` at ~line 170, inside `confirm_callback`) so tests can shorten it. Use `grep`, not hardcoded line numbers — they drift. |
| Modify: `tests/test_server.py` | Add 6 new tests + 1 shared helper (`_consume_sse`); update an existing fixture if needed |

No new modules. No SPA or model changes. No new dependencies.

---

## Gap Note (not a task in this plan)

While auditing for this plan, I noticed `_requires_confirmation` (`src/elmsley/agent.py:172-178`) returns `False` unconditionally when `autonomy_level == "high"`. CLAUDE.md product principle #4 says: *"for medical, financial, or irreversible actions, always ask for explicit confirmation regardless of autonomy settings."* Currently the only enforcement is a sentence in the system prompt (`src/elmsley/agent.py:48-49`) — a soft request, not a hard guarantee.

This is a **feature gap, not a test gap.** Closing it requires deciding (a) which tools are "high-stakes" (probably a subset of `WRITE_TOOLS` + `delete_event` + `manage_email` with trash/delete actions + `send_email`), and (b) whether to add a `HIGH_STAKES_TOOLS` frozenset that always confirms. I am flagging it here and **not** including it in this test plan — it belongs in a separate brainstorm/plan.

---

### Task 1: Make confirm timeout configurable for tests

**Files:**
- Modify: `src/elmsley/server.py` (add constant near `_SESSION_TTL`)
- Modify: `src/elmsley/server.py` (use the constant inside `confirm_callback`)

- [ ] **Step 0: Record the regression baseline (before ANY change)**

On the clean tree, run `uv run --active pytest -q` and record the exact passed/skipped/failed counts and the ids of any failing tests. Task 9 Step 2 compares against this — "no *new* failures vs. this baseline" is the success criterion, not a hardcoded "4 failures."

- [ ] **Step 1: Read current state**

Run: `grep -n "120.0\|_SESSION_TTL = " src/elmsley/server.py`
Expected: one match for `_SESSION_TTL = 3600.0` and one match for `timeout=120.0` (the latter inside the `confirm_callback` closure in the `/chat` handler). Exact line numbers will drift — locate by the matched text, not by line number.

- [ ] **Step 2: Add the constant near other module constants**

In `src/elmsley/server.py`, immediately after the `_SESSION_TTL = 3600.0` line, add:

```python
_CONFIRM_TIMEOUT_S = 120.0  # how long the agent waits for POST /confirm before treating as declined
```

- [ ] **Step 3: Use the constant in `confirm_callback`**

In `src/elmsley/server.py`, replace the literal `timeout=120.0` (inside `confirm_callback`'s `asyncio.wait_for`) with `timeout=_CONFIRM_TIMEOUT_S`. The name resolves as a module global at call time, so monkeypatching `srv._CONFIRM_TIMEOUT_S` in tests takes effect (relied on by Task 5).

- [ ] **Step 4: Run the existing suite to verify nothing broke**

Run: `uv run --active pytest tests/test_server.py -q`
Expected: 7 passed (the 7 from before this plan).

- [ ] **Step 5: Commit**

```bash
git add src/elmsley/server.py
git commit -m "refactor(server): extract confirm timeout to module constant"
```

---

### Task 2: Add shared SSE-consume helper

**Files:**
- Modify: `tests/test_server.py` (add helper near top, after imports)

- [ ] **Step 1: Add the helper function and a config-isolation fixture**

After the existing `clear_sessions` fixture in `tests/test_server.py`, add a **factory fixture** (so all six confirm tests share one config-isolation path — no per-test hand-rolled `monkeypatch`/`try-finally`):

```python
@pytest.fixture()
def confirm_env(monkeypatch):
    """Factory: pin autonomy level + ELMSLEY_WEB_AUTO_CONFIRM deterministically.

    The user's real ~/.config and shell env must not bleed into confirm tests.
    Call the yielded function to apply config; it returns the `elmsley.server`
    module (so callers can also monkeypatch e.g. _CONFIRM_TIMEOUT_S on it).
    _config is restored on teardown. Every confirm-flow test uses this — do not
    re-implement the setup/teardown inline.
    """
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


async def _consume_sse(client, body: dict):
    """Async-iterate over (event, data) tuples from a POST /chat SSE stream.

    Yields complete frames as the server sends them. Caller is responsible for
    breaking out when it's seen enough — the stream stays open until the server
    sends `done`."""
    import httpx  # noqa: F401  (caller already imported)
    async with client.stream("POST", "/chat", json=body) as r:
        assert r.status_code == 200
        cur_event = None
        async for line in r.aiter_lines():
            if line.startswith("event:"):
                cur_event = line.removeprefix("event:").strip()
            elif line.startswith("data:") and cur_event:
                yield cur_event, line.removeprefix("data:").strip()
                cur_event = None
            elif line == "":
                cur_event = None  # frame boundary
```

- [ ] **Step 2: Verify imports compile (run existing tests)**

Run: `uv run --active pytest tests/test_server.py -q`
Expected: 7 passed. (The helper isn't used yet.)

- [ ] **Step 3: Don't commit yet — bundle with Task 3's first real use.**

---

### Task 3: Test — confirm_request emitted and tool runs on accept (medium autonomy, write tool)

**Files:**
- Modify: `tests/test_server.py` (append test)

- [ ] **Step 1: Write the failing test**

Append to `tests/test_server.py`:

```python
@pytest.mark.asyncio
async def test_confirm_flow_accept_resolves_callback(confirm_env):
    """Server emits confirm_request for a write tool at medium autonomy, then
    resumes the agent with True when /confirm receives {accept: true}."""
    import httpx

    confirm_env()  # medium autonomy, env bypass cleared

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

    confirm_seen = asyncio.Event()
    session_id_holder: dict = {}

    async def stream_task(client):
        async for event, data in _consume_sse(client, {"message": "send it", "session_id": ""}):
            if event == "session":
                session_id_holder["sid"] = data
            elif event == "confirm_request":
                confirm_seen.set()
            elif event == "done":
                return

    async def poster_task(client):
        await asyncio.wait_for(confirm_seen.wait(), timeout=5)
        r = await client.post(
            f"/confirm/{session_id_holder['sid']}",
            json={"accept": True},
        )
        assert r.status_code == 200
        assert r.json() == {"ok": True}

    with patch("elmsley.server.run_agent_loop", new=fake_loop):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as ac:
            await asyncio.wait_for(
                asyncio.gather(stream_task(ac), poster_task(ac)),
                timeout=10,
            )

    assert decision == {"accepted": True, "fallback": None}
```

- [ ] **Step 2: Run, expect FAIL**

Run: `uv run --active pytest tests/test_server.py::test_confirm_flow_accept_resolves_callback -xvs`
Expected: PASS (the wiring already works after today's fix; this test just locks it down).

Note: if it fails, double-check that `confirm_env()` was actually called (the fixture is a factory — requesting it without calling it applies nothing), and that `clear_sessions` (which only touches `_sessions`) isn't masking a stale `_config`.

- [ ] **Step 3: Commit (will batch with subsequent tests)**

Don't commit yet — bundle with Tasks 4–7.

---

### Task 4: Test — decline path returns False and surfaces in callback

**Files:**
- Modify: `tests/test_server.py` (append test)

- [ ] **Step 1: Write the test**

```python
@pytest.mark.asyncio
async def test_confirm_flow_decline_resolves_false(confirm_env):
    """POST /confirm with accept=false makes confirm_callback return (False, None)."""
    import httpx

    confirm_env()  # medium autonomy, env bypass cleared

    decision: dict = {}

    async def fake_loop(user_input, history, config, confirm_callback=None, on_token=None, **_kw):
        tc = ToolCall(id="t1", name="send_email", arguments={"to": "x@y.com"})
        if confirm_callback:
            accepted, fallback = await confirm_callback(tc)
            decision["accepted"] = accepted
            decision["fallback"] = fallback
        return [
            Message(role=Role.USER, content=user_input),
            Message(role=Role.ASSISTANT, content="ok"),
        ]

    confirm_seen = asyncio.Event()
    sid: dict = {}

    async def stream_task(client):
        async for event, data in _consume_sse(client, {"message": "go", "session_id": ""}):
            if event == "session":
                sid["v"] = data
            elif event == "confirm_request":
                confirm_seen.set()
            elif event == "done":
                return

    async def poster_task(client):
        await asyncio.wait_for(confirm_seen.wait(), timeout=5)
        r = await client.post(f"/confirm/{sid['v']}", json={"accept": False})
        assert r.status_code == 200

    with patch("elmsley.server.run_agent_loop", new=fake_loop):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as ac:
            await asyncio.wait_for(
                asyncio.gather(stream_task(ac), poster_task(ac)),
                timeout=10,
            )

    assert decision == {"accepted": False, "fallback": None}
```

- [ ] **Step 2: Run, expect PASS**

Run: `uv run --active pytest tests/test_server.py::test_confirm_flow_decline_resolves_false -xvs`

---

### Task 5: Test — confirm timeout treats tool as declined

**Files:**
- Modify: `tests/test_server.py` (append test)

This is why we extracted `_CONFIRM_TIMEOUT_S` in Task 1.

- [ ] **Step 1: Write the test**

```python
@pytest.mark.asyncio
async def test_confirm_flow_timeout_treated_as_decline(confirm_env, monkeypatch):
    """If the user never POSTs /confirm, the server times out and returns False.

    `confirm_env()` pins autonomy=medium and clears the auto-confirm env var so
    the test isn't a silent no-op for users with autonomy=high in their config.
    """
    import httpx

    srv = confirm_env()  # medium autonomy, env bypass cleared
    monkeypatch.setattr(srv, "_CONFIRM_TIMEOUT_S", 0.2)

    decision: dict = {}

    async def fake_loop(user_input, history, config, confirm_callback=None, on_token=None, **_kw):
        tc = ToolCall(id="t1", name="send_email", arguments={"to": "x@y.com"})
        if confirm_callback:
            accepted, fallback = await confirm_callback(tc)
            decision["accepted"] = accepted
        return [
            Message(role=Role.USER, content=user_input),
            Message(role=Role.ASSISTANT, content="timed"),
        ]

    async def stream_task(client):
        async for event, _ in _consume_sse(client, {"message": "go", "session_id": ""}):
            if event == "done":
                return

    with patch("elmsley.server.run_agent_loop", new=fake_loop):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as ac:
            await asyncio.wait_for(stream_task(ac), timeout=5)

    assert decision == {"accepted": False}
```

- [ ] **Step 2: Run, expect PASS**

Run: `uv run --active pytest tests/test_server.py::test_confirm_flow_timeout_treated_as_decline -xvs`

---

### Task 6: Test — POST /confirm for unknown session returns 404

**Files:**
- Modify: `tests/test_server.py` (append test)

- [ ] **Step 1: Write the test (sync — uses TestClient since no streaming)**

```python
def test_confirm_unknown_session_returns_404(client):
    r = client.post("/confirm/nonexistent-session-id", json={"accept": True})
    assert r.status_code == 404
    assert r.json() == {"error": "no pending confirmation"}
```

- [ ] **Step 2: Run, expect PASS**

Run: `uv run --active pytest tests/test_server.py::test_confirm_unknown_session_returns_404 -xvs`

---

### Task 7: Test — autonomy=high bypasses confirm entirely (CHARACTERIZATION test — locks in behavior CLAUDE.md says is WRONG)

> ⚠️ **READ THIS BEFORE THE TEST GOES GREEN.** This is a *characterization* test: it documents the **current** behavior, which **contradicts** CLAUDE.md product principle #4 ("for medical, financial, or irreversible actions, always ask for explicit confirmation regardless of autonomy settings"). `send_email` is exactly such an action, yet `autonomy=high` bypasses confirmation unconditionally (see the Gap Note above). **A green checkmark here does NOT mean the behavior is correct — it means the known-wrong behavior has not yet regressed further.** When the high-stakes carve-out (Follow-Up item 1) lands, this test is *expected to break*, and breaking it is the *correct* signal — update it then, do not "fix" it by relaxing the assertion. The loud docstring + comment below must survive into the committed code.

**Files:**
- Modify: `tests/test_server.py` (append test)

- [ ] **Step 1: Write the test**

```python
@pytest.mark.asyncio
async def test_autonomy_high_skips_confirm_request_CHARACTERIZATION(confirm_env):
    """CHARACTERIZATION TEST — locks in KNOWN-WRONG behavior, do not read green as correct.

    At autonomy=high the server's confirm_callback returns True immediately and
    never emits a confirm_request event, even for send_email. This CONTRADICTS
    CLAUDE.md product principle #4 (high-stakes actions must always confirm).
    See the plan's 'Gap Note' and Follow-Up item 1. When the HIGH_STAKES_TOOLS
    carve-out lands, this test SHOULD fail — that failure is the desired signal
    that the bug is fixed. Update the test then; do not weaken this assertion.
    """
    import httpx

    confirm_env(autonomy="high")  # env bypass cleared, so this isolates the autonomy path

    decision: dict = {}

    async def fake_loop(user_input, history, config, confirm_callback=None, on_token=None, **_kw):
        tc = ToolCall(id="t1", name="send_email", arguments={"to": "x@y.com"})
        if confirm_callback:
            accepted, _ = await confirm_callback(tc)
            decision["accepted"] = accepted
        return [
            Message(role=Role.USER, content=user_input),
            Message(role=Role.ASSISTANT, content="ok"),
        ]

    events_seen: list[str] = []

    async def stream_task(client):
        async for event, _ in _consume_sse(client, {"message": "go", "session_id": ""}):
            events_seen.append(event)
            if event == "done":
                return

    with patch("elmsley.server.run_agent_loop", new=fake_loop):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as ac:
            await asyncio.wait_for(stream_task(ac), timeout=5)

    # See docstring: these assertions encode KNOWN-WRONG behavior on purpose.
    assert decision == {"accepted": True}
    assert "confirm_request" not in events_seen
```

- [ ] **Step 2: Run, expect PASS**

Run: `uv run --active pytest tests/test_server.py::test_autonomy_high_skips_confirm_request_CHARACTERIZATION -xvs`

---

### Task 8: Test — ELMSLEY_WEB_AUTO_CONFIRM=1 bypasses confirm (even at medium autonomy)

**Files:**
- Modify: `tests/test_server.py` (append test)

- [ ] **Step 1: Write the test**

```python
@pytest.mark.asyncio
async def test_env_auto_confirm_skips_confirm_request(confirm_env):
    """ELMSLEY_WEB_AUTO_CONFIRM=1 short-circuits the confirm callback at medium autonomy."""
    import httpx

    confirm_env(autonomy="medium", auto_confirm="1")

    decision: dict = {}

    async def fake_loop(user_input, history, config, confirm_callback=None, on_token=None, **_kw):
        tc = ToolCall(id="t1", name="send_email", arguments={"to": "x@y.com"})
        if confirm_callback:
            accepted, _ = await confirm_callback(tc)
            decision["accepted"] = accepted
        return [
            Message(role=Role.USER, content=user_input),
            Message(role=Role.ASSISTANT, content="ok"),
        ]

    events_seen: list[str] = []

    async def stream_task(client):
        async for event, _ in _consume_sse(client, {"message": "go", "session_id": ""}):
            events_seen.append(event)
            if event == "done":
                return

    with patch("elmsley.server.run_agent_loop", new=fake_loop):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as ac:
            await asyncio.wait_for(stream_task(ac), timeout=5)

    assert decision == {"accepted": True}
    assert "confirm_request" not in events_seen
```

(Teardown of `_config` and the env var is handled by the `confirm_env` fixture — no inline `try/finally` needed.)

- [ ] **Step 2: Run, expect PASS**

Run: `uv run --active pytest tests/test_server.py::test_env_auto_confirm_skips_confirm_request -xvs`

---

### Task 9: Full suite check and commit

- [ ] **Step 1: Run the full server suite**

Run: `uv run --active pytest tests/test_server.py -v`
Expected: 13 passed (7 existing + 6 new). No new failures elsewhere.

- [ ] **Step 2: Run the full project suite to catch regressions**

First, **establish the baseline before touching anything** (do this at Task 1 Step 1, record the numbers): `uv run --active pytest -q` on a clean tree. Note the exact passed/skipped/failed counts and *which* tests fail.

Then re-run after this plan: `uv run --active pytest -q`. The only delta should be +6 passed (the new confirm tests). Any pre-existing `tests/test_files.py` failures (historically `AttributeError: None does not have the attribute 'open'`, optional-dep related) must match the baseline set *exactly* — same test ids, same count. Do not treat "4 failures" as a fixed expectation; treat "no new failures vs. the baseline you recorded" as the success criterion. If the baseline differs from what you expected, stop and report rather than rationalizing.

- [ ] **Step 3: Commit**

```bash
git add tests/test_server.py
git commit -m "test(server): cover the tool-confirmation server contract

Adds 6 tests for the server-side /chat → confirm_request → POST /confirm
contract that the SPA (wired in b8d6f8e) depends on. Covers accept, decline,
timeout-as-decline, unknown-session 404, autonomy=high bypass (a
characterization test for behavior that contradicts CLAUDE.md principle #4 —
see plan Gap Note), and ELMSLEY_WEB_AUTO_CONFIRM env-var bypass. run_agent_loop
is mocked, so this does not cover the SPA JS or the agent's _requires_confirmation
decision (see plan Follow-Up). Uses httpx.AsyncClient on a single event loop so
streamed SSE consumption and the /confirm POST run concurrently in one test."
```

---

## Follow-Up (out of scope for this plan)

- **SPA / agent-level coverage for the actual dead-code bug.** These tests mock `run_agent_loop`, so they protect the *server contract* but not the two layers where `b8d6f8e` actually fixed dead code: (a) the SPA JS that listens for `confirm_request` and POSTs `/confirm` — needs a browser/DOM-level test (Playwright or jsdom), and (b) the agent's `_requires_confirmation` actually invoking `confirm_callback` — needs a test that exercises the real agent loop with a stubbed model. Without these, a regression in the SPA wiring (the original failure mode) would still slip through green. Scope and prioritize separately.
- **High-stakes carve-out (see Gap Note above).** Decide which tools always confirm regardless of `autonomy_level`, then add `HIGH_STAKES_TOOLS` and update `_requires_confirmation`. **When this lands, Task 7's characterization test is expected to fail — that failure is correct; update the test to assert the new (correct) behavior, do not weaken it.**
- **Decline-with-fallback for web.** CLI lets users explain what to do instead when declining a tool (`cli.py:51`). Web's `/confirm` endpoint accepts only `{accept: bool}`. If we want parity, add an optional `fallback: str | None` to `ConfirmRequest` and pipe it back through the callback. Plumbing also needs SPA UI (text field on the decline path).
- **`tests/test_files.py` triage.** 4 failing tests (`AttributeError: None does not have the attribute 'open'`) — likely missing optional deps in your env. Either install `[files]` extra or skip the tests when the dep is absent.
