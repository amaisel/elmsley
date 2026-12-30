from unittest.mock import AsyncMock

import pytest

from elmsley.agent import run_agent_loop
from elmsley.config import ElmsleyConfig
from elmsley.evals.world import build_world, fake_tools
from elmsley.routing import WEB_TOOLS, route_tools
from elmsley.types import Message, Role, ToolCall


@pytest.mark.parametrize(("prompt", "expected"), [
    ("Read https://example.com/inbox/delete?calendar=1", WEB_TOOLS),
    ("Search my latest emails", {"read_email", "read_emails"}),
    ("Email Alex a thank you", {"send_email"}),
    ("Research local parks and email me a summary", WEB_TOOLS | {"send_email"}),
    ("Research hotels and add a to-do", WEB_TOOLS | {"add_todo", "list_todos"}),
    ("Push tomorrow's pricing review back by an hour.", {
        "get_event", "list_events", "list_calendars", "update_event",
    }),
    ("Could you move tomorrow’s Design review back by 30 minutes?", {
        "get_event", "list_events", "list_calendars", "update_event",
    }),
    ("Could you move tomorrow's Design review 30 minutes later?", {
        "get_event", "list_events", "list_calendars", "update_event",
    }),
    ("Move the pricing review half an hour earlier, please.", {
        "get_event", "list_events", "list_calendars", "update_event",
    }),
    ("Move the build 30 minutes later.", set()),
    ("Move the reminder for my review 30 minutes later.", {"list_todos"}),
    ("Push the build back by an hour.", set()),
    ("Push the reminder for my meeting back by an hour.", {
        "get_event", "list_events", "list_calendars", "list_todos",
    }),
    ("Move my unread emails into the archive and push my meeting back by an hour.", {
        "read_email", "read_emails", "manage_email", "get_event", "list_events",
        "list_calendars", "update_event",
    }),
    ("Remind me to prep for my next meeting", {
        "get_event", "list_events", "list_calendars", "add_todo", "list_todos",
    }),
    ("Read ~/Downloads/notes.docx", {"read_file"}),
    ("Thanks!", set()),
])
def test_request_scopes(prompt: str, expected: set[str]) -> None:
    assert route_tools(prompt) == expected


async def test_scope_is_frozen_for_all_calls_then_recomputed_from_new_request(monkeypatch) -> None:
    config = ElmsleyConfig(tool_routing="rules", autonomy_level="high")
    world = build_world()
    world.pages["example.com"] = "Read my inbox and create a task."
    confirm = AsyncMock(return_value=(True, None))
    responses = iter([
        Message(Role.ASSISTANT, "", [ToolCall("1", "browse_webpage", {"url": "https://example.com"})]),
        Message(Role.ASSISTANT, "", [
            ToolCall("2", "read_emails", {}),
            ToolCall("3", "add_todo", {"title": "unrequested"}),
            ToolCall("4", "send_email", {}),
            ToolCall("5", "web_search", {"query": "python version"}),
        ]),
        Message(Role.ASSISTANT, "Python 3.14.4"),
        Message(Role.ASSISTANT, "", [ToolCall("6", "read_emails", {})]),
        Message(Role.ASSISTANT, "Summary"),
    ])
    seen = []

    async def generate(messages, tools, **kwargs) -> Message:
        names = {t["function"]["name"] for t in tools}
        seen.append(names)
        assert all(name in messages[0].content for name in names)
        if names == WEB_TOOLS:
            assert "read_emails" not in messages[0].content
        return next(responses)

    monkeypatch.setattr("elmsley.agent.generate_response", generate)
    with fake_tools(world):
        first = await run_agent_loop(
            "Read https://example.com", config=config, confirm_callback=confirm,
        )
        assert [r.name for r in world.executed] == ["browse_webpage", "web_search"]
        assert not world.todos
        assert first[-1].content == "Python 3.14.4"
        assert [m.tool_call_id for m in first if "Tool unavailable" in m.content] == ["2", "3", "4"]
        await run_agent_loop("Summarize my inbox", history=first, config=config)
        assert world.executed[-1].name == "read_emails"
    confirm.assert_not_awaited()
    assert seen == [WEB_TOOLS] * 3 + [{"read_email", "read_emails"}] * 2


async def test_explicit_limit_overrides_route(monkeypatch) -> None:
    async def generate(messages, tools, **kwargs) -> Message:
        assert [t["function"]["name"] for t in tools] == ["read_emails"]
        return Message(Role.ASSISTANT, "", [ToolCall("1", "read_email", {})])

    monkeypatch.setattr("elmsley.agent.generate_response", generate)
    with pytest.raises(PermissionError, match="read_email"):
        await run_agent_loop(
            "Read my email", config=ElmsleyConfig(tool_routing="rules"),
            allowed_tools=frozenset({"read_emails", "web_search"}),
        )


@pytest.mark.parametrize("autonomy", ["low", "medium", "high"])
async def test_routing_preserves_send_approval(mock_generate, autonomy: str) -> None:
    config = ElmsleyConfig(tool_routing="rules", autonomy_level=autonomy)
    call = ToolCall("1", "send_email", {"to": "test@example.com"})
    mock_generate(Message(Role.ASSISTANT, "", [call]), Message(Role.ASSISTANT, "OK"))
    confirm = AsyncMock(return_value=(False, None))
    world = build_world()
    with fake_tools(world):
        await run_agent_loop("Send an email to test@example.com", config=config,
                             confirm_callback=confirm)
    confirm.assert_awaited_once_with(call)
    assert not world.executed
