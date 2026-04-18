import pytest

from elmsley.agent import _requires_confirmation, run_agent_loop
from elmsley.config import ElmsleyConfig
from elmsley.types import Message, Role, ToolCall


async def test_simple_response(mock_generate, config):
    mock_generate(Message(role=Role.ASSISTANT, content="Hi there!"))
    messages = await run_agent_loop("hello", config=config)
    final = [m for m in messages if m.role == Role.ASSISTANT][-1]
    assert final.content == "Hi there!"


async def test_tool_call_then_response(mock_generate, config):
    mock_generate(
        Message(
            role=Role.ASSISTANT,
            content="",
            tool_calls=[ToolCall(id="abc", name="web_search", arguments={"query": "test"})],
        ),
        Message(role=Role.ASSISTANT, content="Found results."),
    )
    messages = await run_agent_loop("search for test", config=config)
    tool_msgs = [m for m in messages if m.role == Role.TOOL]
    assert len(tool_msgs) == 1
    assert isinstance(tool_msgs[0].content, str)
    final = [m for m in messages if m.role == Role.ASSISTANT][-1]
    assert final.content == "Found results."


async def test_unknown_tool(mock_generate, config):
    mock_generate(
        Message(
            role=Role.ASSISTANT,
            content="",
            tool_calls=[ToolCall(id="xyz", name="fake_tool", arguments={})],
        ),
        Message(role=Role.ASSISTANT, content="Sorry, couldn't do that."),
    )
    messages = await run_agent_loop("do something", config=config)
    tool_msgs = [m for m in messages if m.role == Role.TOOL]
    assert len(tool_msgs) == 1
    assert "Unknown tool" in tool_msgs[0].content


async def test_max_iterations_guard(mock_generate, config):
    # Model always returns a tool call, never a final response
    infinite_tool = Message(
        role=Role.ASSISTANT,
        content="",
        tool_calls=[ToolCall(id="loop", name="web_search", arguments={"query": "x"})],
    )
    mock_generate(*[infinite_tool] * 15)
    messages = await run_agent_loop("loop", config=config, max_iterations=3)
    tool_msgs = [m for m in messages if m.role == Role.TOOL]
    assert len(tool_msgs) == 3
    assert any(
        m.role == Role.ASSISTANT and "max_iterations" in m.content
        for m in messages
    )


def test_requires_confirmation_low():
    config = ElmsleyConfig(autonomy_level="low")
    tc = ToolCall(id="a", name="web_search", arguments={})
    assert _requires_confirmation(tc, config) is True


def test_requires_confirmation_medium_read():
    config = ElmsleyConfig(autonomy_level="medium")
    tc = ToolCall(id="a", name="web_search", arguments={})
    assert _requires_confirmation(tc, config) is False


def test_requires_confirmation_medium_write():
    config = ElmsleyConfig(autonomy_level="medium")
    tc = ToolCall(id="a", name="send_email", arguments={})
    assert _requires_confirmation(tc, config) is True


def test_requires_confirmation_high():
    config = ElmsleyConfig(autonomy_level="high")
    tc = ToolCall(id="a", name="send_email", arguments={})
    assert _requires_confirmation(tc, config) is False


@pytest.mark.parametrize("tool_name", [
    "send_email", "reply_email", "forward_email", "manage_email", "download_attachment",
    "create_event", "update_event", "delete_event", "respond_to_event",
])
def test_write_tools_require_confirmation_at_medium(tool_name):
    config = ElmsleyConfig(autonomy_level="medium")
    tc = ToolCall(id="a", name=tool_name, arguments={})
    assert _requires_confirmation(tc, config) is True


@pytest.mark.parametrize("tool_name", [
    "read_emails", "read_email", "list_events", "get_event",
    "list_calendars", "web_search",
])
def test_read_tools_no_confirmation_at_medium(tool_name):
    config = ElmsleyConfig(autonomy_level="medium")
    tc = ToolCall(id="a", name=tool_name, arguments={})
    assert _requires_confirmation(tc, config) is False


async def test_declined_tool_injects_user_message(mock_generate, config):
    """On decline with fallback, agent receives a user message with context."""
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
    assert any(
        "I declined send_email" in m.content and "Please draft it instead." in m.content
        for m in user_msgs
    )


async def test_declined_tool_no_fallback_no_user_message(mock_generate, config):
    """On decline with no fallback, no extra user message is injected."""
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
