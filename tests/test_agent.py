import pytest

from elmsley.agent import _requires_confirmation, is_high_stakes, run_agent_loop
from elmsley.config import ElmsleyConfig
from elmsley.types import Message, Role, ToolCall


@pytest.fixture(autouse=True)
def stub_web_search(monkeypatch):
    """The agent tests exercise the loop, not the search backend: stub web_search."""
    from elmsley.tools import get_tool

    async def fake_search(query: str, max_results: int = 5) -> str:
        return f"Example result for {query}\nhttps://example.com\nA stubbed search result."

    monkeypatch.setattr(get_tool("web_search"), "execute", fake_search)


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


def test_requires_confirmation_high_low_stakes_write():
    config = ElmsleyConfig(autonomy_level="high")
    tc = ToolCall(id="a", name="create_event", arguments={"title": "Lunch"})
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


@pytest.mark.parametrize("autonomy", ["low", "medium", "high"])
@pytest.mark.parametrize(("tool_name", "arguments"), [
    ("send_email", {"to": "x@y.com"}),
    ("reply_email", {"message_id": "m1", "body": "hi"}),
    ("forward_email", {"message_id": "m1", "to": "x@y.com"}),
    ("delete_event", {"event_id": "e1"}),
    ("manage_email", {"message_id": "m1", "action": "trash"}),
    ("create_event", {"title": "x", "attachment_paths": ["~/a.pdf"]}),
    # Adding TRASH or SPAM is trashing or reporting by another name.
    ("manage_email", {"message_id": "m1", "action": "add_labels", "label_ids": ["TRASH"]}),
    ("manage_email", {"message_id": "m1", "action": "add_labels", "label_ids": ["spam"]}),
    # Guests see the event and its description: it leaves the machine.
    ("create_event", {"title": "x", "attendees": ["someone@example.com"]}),
    ("update_event", {"event_id": "e1", "attendees": ["someone@example.com"]}),
    ("update_event", {"event_id": "e1", "description": "New meeting notes"}),
    ("update_event", {"event_id": "e1", "attendees": []}),
    # The organiser is told the answer.
    ("respond_to_event", {"event_id": "e1", "response": "accepted"}),
])
def test_high_stakes_always_confirm(autonomy, tool_name, arguments):
    """CLAUDE.md principle 4: irreversible or outbound actions confirm at every level."""
    tc = ToolCall(id="a", name=tool_name, arguments=arguments)
    assert is_high_stakes(tc)
    assert _requires_confirmation(tc, ElmsleyConfig(autonomy_level=autonomy)) is True


@pytest.mark.parametrize("label_ids", [
    "TRASH", "trash", " Spam ", '["TRASH"]', '"TRASH"', '["INBOX", "spam"]', "INBOX,TRASH",
    ["INBOX,TRASH"], [["TRASH"]], ['["TRASH"]'], ("TRASH",),
    # Unrecognised shapes ask, because nobody can say what they would do.
    {"id": "TRASH"}, {}, 7, True, [None], ["TRA\u200bSH"], "['TRASH']", "INBOX TRASH",
    pytest.param("[" * 5000, id="very-deep"),
])
async def test_trash_and_spam_labels_ask_whatever_their_shape(
    mock_generate, monkeypatch, label_ids,
):
    from unittest.mock import AsyncMock

    from elmsley.tools import get_tool

    execute = AsyncMock(return_value="labelled")
    monkeypatch.setattr(get_tool("manage_email"), "execute", execute)
    args = {"message_id": "m1", "action": "add_labels", "label_ids": label_ids}
    mock_generate(Message(Role.ASSISTANT, "", [ToolCall("one", "manage_email", args)]))
    asked = AsyncMock(return_value=(False, None))
    await run_agent_loop("Label it", config=ElmsleyConfig(autonomy_level="high"),
                         confirm_callback=asked)
    asked.assert_awaited_once()
    execute.assert_not_awaited()


@pytest.mark.parametrize(("label_ids", "sent"), [
    ("Label_12", ["Label_12"]), ('["Label_12", "starred"]', ["Label_12", "STARRED"]),
    ([["Label_12"], "a,b"], ["Label_12", "a", "b"]), (None, []),
])
async def test_the_checked_labels_are_the_ones_sent(mock_generate, monkeypatch, label_ids, sent):
    from unittest.mock import AsyncMock

    from elmsley.tools import get_tool

    execute = AsyncMock(return_value="labelled")
    monkeypatch.setattr(get_tool("manage_email"), "execute", execute)
    args = {"message_id": "m1", "action": "add_labels", "label_ids": label_ids}
    mock_generate(Message(Role.ASSISTANT, "", [ToolCall("one", "manage_email", args)]))
    await run_agent_loop("Label it", config=ElmsleyConfig(autonomy_level="high"))
    execute.assert_awaited_once_with(message_id="m1", action="add_labels", label_ids=sent)


@pytest.mark.parametrize(("tool_name", "arguments"), [
    ("manage_email", {"message_id": "m1", "action": "archive"}),
    ("send_email_like_but_not", {}),
    ("create_event", {"title": "x", "attachment_paths": []}),
    ("create_event", {"title": "x", "attendees": []}),
    ("manage_email", {"message_id": "m1", "action": "add_labels", "label_ids": ["Receipts"]}),
    ("complete_todo", {"todo_id": 1}),
])
def test_not_high_stakes(tool_name, arguments):
    assert not is_high_stakes(ToolCall(id="a", name=tool_name, arguments=arguments))


async def test_high_stakes_without_confirm_callback_is_declined(mock_generate, monkeypatch):
    """With nobody to ask, a high-stakes call is declined rather than run."""
    executed: list[str] = []

    async def fake_send(**kwargs):
        executed.append("send_email")
        return "sent"

    from elmsley.tools import get_tool

    monkeypatch.setattr(get_tool("send_email"), "execute", fake_send)
    mock_generate(
        Message(
            role=Role.ASSISTANT,
            content="",
            tool_calls=[ToolCall(id="s", name="send_email", arguments={"to": "x@y.com"})],
        ),
        Message(role=Role.ASSISTANT, content="Done."),
    )
    messages = await run_agent_loop(
        "send it", config=ElmsleyConfig(autonomy_level="high"), confirm_callback=None,
    )
    assert executed == []
    tool_msgs = [m for m in messages if m.role == Role.TOOL]
    assert tool_msgs[0].content == "Action declined by user."


def test_system_prompt_gives_the_time_and_zone_and_every_tool():
    """Calendar requests need the time of day and the user's offset, not just
    the date; and a tool missing from the prompt's list gets overlooked."""
    from datetime import datetime

    from elmsley.agent import _system_prompt
    from elmsley.tools import tools_as_json_schema

    prompt = _system_prompt()
    now = datetime.now().astimezone()
    assert now.strftime("%Y") in prompt
    assert now.strftime("%z")[:3] in prompt.replace(":", "")
    for entry in tools_as_json_schema():
        assert entry["function"]["name"] in prompt, entry["function"]["name"]


async def test_conversation_clock_refreshes_without_editing_history(mock_generate, config):
    from datetime import datetime

    start = datetime(2026, 12, 20, 23, 55)
    history = await run_agent_loop("Hi", config=config, now=start)
    later = datetime(2026, 12, 21, 0, 5)
    result = await run_agent_loop("What time?", history=history, config=config, now=later)
    assert "December 20, 2026, 23:55" in history[0].content
    assert "December 21, 2026, 00:05" in result[0].content
    assert [m.role for m in result].count(Role.SYSTEM) == 1
    assert result[1:len(history)] == history[1:]


@pytest.mark.parametrize(("level", "name"), [("low", "add_todo"), ("medium", "complete_todo")])
async def test_required_confirmation_fails_closed_without_callback(
    mock_generate, monkeypatch, level, name,
):
    from unittest.mock import AsyncMock

    from elmsley.tools import get_tool

    execute = AsyncMock(return_value="changed")
    monkeypatch.setattr(get_tool(name), "execute", execute)
    mock_generate(Message(Role.ASSISTANT, "", [ToolCall("one", name, {})]))
    messages = await run_agent_loop("Do that", config=ElmsleyConfig(autonomy_level=level))
    execute.assert_not_awaited()
    assert any(m.role == Role.TOOL and "declined" in m.content for m in messages)


async def test_custom_system_instructions_survive_clock_refresh(mock_generate, config):
    custom = Message(Role.SYSTEM, "Answer in French.")
    result = await run_agent_loop("Hi", history=[custom], config=config)
    assert result[0] == custom
