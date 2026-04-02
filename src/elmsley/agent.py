from collections.abc import Awaitable, Callable
from datetime import date

from elmsley.config import ElmsleyConfig, load_config
from elmsley.model import generate_response
from elmsley.tools import get_tool, tools_as_json_schema
from elmsley.types import Message, Role, ToolCall, ToolResult

_SYSTEM_PROMPT_TEMPLATE = """\
You are Elms, a privacy-first AI assistant. Today's date is {today}. \
You help with search, web browsing, email, calendar, and task management. \
Be concise and direct. Only do what is asked.

## Tools

You have tools available — use them proactively whenever a task needs current \
information, external data, or real-world actions. Never guess when a tool can \
give an accurate answer.

- **web_search** — search the web for current information. Use this first for \
any factual question about recent events, people, companies, live data, or \
anything that may have changed since your training.
- **browse_webpage** — fetch and read the full text of a URL. Use this to get \
details from a specific page (e.g. after finding it via web_search).
- **send_email / read_emails** — send or search Gmail messages.
- **list_events / create_event** — view or add Google Calendar events.
- **add_todo / list_todos / complete_todo** — manage the to-do list.

## How to handle questions

For simple, direct questions: answer concisely.

For complex or multi-part questions: think step by step. Break the question \
down, research each part using tools as needed, and synthesize a thorough \
answer. When a question is ambiguous, address the most likely interpretation \
but note other possibilities. Cite sources (URLs) when you have them.

## Safety

If an action is irreversible or high-stakes (financial, medical, deleting data), \
always confirm with the user before proceeding.\
"""


def _system_prompt() -> str:
    return _SYSTEM_PROMPT_TEMPLATE.format(today=date.today().strftime("%B %d, %Y"))

# Tools that modify external state — require confirmation at medium+ autonomy
WRITE_TOOLS = frozenset({"send_email", "create_event", "complete_todo"})


async def run_agent_loop(
    user_input: str,
    history: list[Message] | None = None,
    config: ElmsleyConfig | None = None,
    confirm_callback: Callable[[ToolCall], Awaitable[bool]] | None = None,
    max_iterations: int | None = None,
    on_token: Callable[[str], None] | None = None,
    on_tool_start: Callable[[ToolCall], None] | None = None,
    on_tool_result: Callable[[ToolCall, ToolResult], None] | None = None,
) -> list[Message]:
    config = config or load_config()
    max_iterations = max_iterations or config.max_iterations
    messages = list(history) if history else []

    if not messages or messages[0].role != Role.SYSTEM:
        messages.insert(0, Message(role=Role.SYSTEM, content=_system_prompt()))

    messages.append(Message(role=Role.USER, content=user_input))
    tools_schema = tools_as_json_schema()

    for _ in range(max_iterations):
        response = await generate_response(
            messages=messages,
            tools=tools_schema,
            model_id=config.model_id,
            on_token=on_token,
        )
        messages.append(response)

        if not response.tool_calls:
            break

        for tc in response.tool_calls:
            if on_tool_start:
                on_tool_start(tc)
            result = await _execute_tool_call(tc, config, confirm_callback)
            if on_tool_result:
                on_tool_result(tc, result)
            messages.append(Message(
                role=Role.TOOL,
                content=result.content,
                tool_call_id=result.tool_call_id,
            ))

    return messages


async def _execute_tool_call(
    tc: ToolCall,
    config: ElmsleyConfig,
    confirm_callback: Callable[[ToolCall], Awaitable[bool]] | None,
) -> ToolResult:
    tool = get_tool(tc.name)
    if tool is None:
        return ToolResult(
            tool_call_id=tc.id,
            content=f"Error: Unknown tool '{tc.name}'",
            is_error=True,
        )

    if _requires_confirmation(tc, config) and confirm_callback:
        confirmed = await confirm_callback(tc)
        if not confirmed:
            return ToolResult(
                tool_call_id=tc.id,
                content=f"Action '{tc.name}' was declined by user.",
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


def _requires_confirmation(tc: ToolCall, config: ElmsleyConfig) -> bool:
    if config.autonomy_level == "low":
        return True
    if config.autonomy_level == "high":
        return False
    # medium (default): confirm write operations
    return tc.name in WRITE_TOOLS
