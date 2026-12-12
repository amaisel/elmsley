"""Browser test: chat UI receives SSE tokens (agent mocked — no MLX)."""

from __future__ import annotations

from collections.abc import Iterator
from typing import TYPE_CHECKING

import pytest

if TYPE_CHECKING:
    from playwright.sync_api import Page

playwright_api = pytest.importorskip(
    "playwright.sync_api",
    reason="uv sync --extra e2e && playwright install chromium",
)
pytest.importorskip("pytest_playwright")


@pytest.fixture
def page(browser_name: str, browser_type_launch_args: dict) -> Iterator[Page]:
    # The plugin's session-scoped sync browser keeps an event loop running
    # during later pytest-asyncio tests. Close it before leaving each test.
    with playwright_api.sync_playwright() as pw:
        browser = getattr(pw, browser_name).launch(**browser_type_launch_args)
        try:
            yield browser.new_page()
        finally:
            browser.close()


@pytest.mark.e2e
def test_chat_shows_streamed_tokens(page, e2e_server_url: str) -> None:
    page.set_default_timeout(25_000)
    page.goto(e2e_server_url + "/?debug=1")
    page.locator("#input").fill("hello e2e")
    page.locator("#send-btn").click()
    page.get_by_text("E2E_OK", exact=False).first.wait_for(state="visible")


@pytest.mark.e2e
def test_only_the_selected_action_is_allowed(page, e2e_server_url: str) -> None:
    page.set_default_timeout(10_000)
    page.goto(e2e_server_url)
    page.locator("#input").fill("check approvals")
    page.locator("#send-btn").click()
    cards = page.locator(".confirm-card")
    cards.filter(has_text="first@example.org").get_by_role("button", name="decline").click()
    cards.filter(has_text="second@example.org").get_by_role("button", name="allow").click()
    page.get_by_text("Decisions declined, allowed", exact=False).first.wait_for(state="visible")
