from dataclasses import dataclass, field
from enum import Enum
from typing import Any


class Role(str, Enum):
    SYSTEM = "system"
    USER = "user"
    ASSISTANT = "assistant"
    TOOL = "tool"


@dataclass
class ToolCall:
    id: str
    name: str
    arguments: dict[str, Any]
    # Set by the agent loop when this call must be confirmed whatever the
    # autonomy level, for example a web search after reading mail.
    # Confirm callbacks that auto-approve must honour it.
    must_confirm: bool = False
    # Set only by the loop after execution. An attempted call in history is
    # not evidence that the model received a successful result.
    succeeded: bool = False
    # IDs returned by list_events, retained for follow-up turns.
    event_ids: frozenset[str] = frozenset()


@dataclass
class ToolResult:
    tool_call_id: str
    content: str
    is_error: bool = False
    blocked_by_routing: bool = False
    # Set when the calendar guard held a write back for a read first.
    held_back: bool = False


@dataclass
class Message:
    role: Role
    content: str
    tool_calls: list[ToolCall] = field(default_factory=list)
    tool_call_id: str | None = None
