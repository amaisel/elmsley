"""Browser test: chat UI receives SSE tokens (agent mocked — no MLX)."""

from __future__ import annotations

import pytest

pytest.importorskip(
    "playwright.sync_api",
    reason="uv sync --extra e2e && playwright install chromium",
)
pytest.importorskip("pytest_playwright")


@pytest.mark.e2e
def test_chat_shows_streamed_tokens(page, e2e_server_url: str) -> None:
    page.set_default_timeout(25_000)
    page.goto(e2e_server_url + "/?debug=1")
    page.locator("#input").fill("hello e2e")
    page.locator("#send-btn").click()
    page.get_by_text("E2E_OK", exact=False).first.wait_for(state="visible")
