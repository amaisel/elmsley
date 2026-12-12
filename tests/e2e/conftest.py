"""Playwright e2e: real uvicorn + patched agent (no MLX)."""

from __future__ import annotations

import threading
import time
import urllib.error
import urllib.request
from collections.abc import Generator
from unittest.mock import patch

import pytest
from uvicorn import Config, Server

from elmsley.server import app
from elmsley.types import Message, Role, ToolCall


@pytest.fixture(scope="module")
def _patched_agent() -> Generator[None, None, None]:
    async def fake_loop(
        user_input: str,
        history: list,
        config,
        on_token=None,
        confirm_callback=None,
        **_kwargs,
    ) -> list[Message]:
        reply = "E2E_OK"
        if user_input == "check approvals":
            results = []
            for to in ("first@example.org", "second@example.org"):
                call = ToolCall("one", "send_email", {"to": to})
                accepted, _ = await confirm_callback(call)
                results.append("allowed" if accepted else "declined")
            reply = "Decisions " + ", ".join(results)
        if on_token:
            on_token(reply[:4])
            on_token(reply[4:])
        return list(history) + [
            Message(role=Role.USER, content=user_input),
            Message(role=Role.ASSISTANT, content=reply),
        ]

    with patch("elmsley.server.run_agent_loop", new=fake_loop):
        yield


@pytest.fixture(scope="module")
def e2e_server_url(_patched_agent: None) -> Generator[str, None, None]:
    port = 18443
    config = Config(app, host="127.0.0.1", port=port, log_level="warning")
    server = Server(config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    url = f"http://127.0.0.1:{port}"
    for _ in range(80):
        try:
            urllib.request.urlopen(url + "/", timeout=2)
            break
        except (urllib.error.URLError, OSError):
            time.sleep(0.15)
    else:
        server.should_exit = True
        pytest.fail("e2e server did not start listening")
    try:
        yield url
    finally:
        server.should_exit = True
        thread.join(timeout=8)
