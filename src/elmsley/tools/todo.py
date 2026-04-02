from elmsley.tools import register
from elmsley.tools.base import ToolDef


async def _add_todo(title: str, due_date: str | None = None) -> str:
    due = f" (due: {due_date})" if due_date else ""
    return f"[STUB] Todo added: {title}{due}"


async def _list_todos() -> str:
    return "[STUB] No todos found"


async def _complete_todo(todo_id: str) -> str:
    return f"[STUB] Completed todo: {todo_id}"


register(ToolDef(
    name="add_todo",
    description="Add a new item to the to-do list.",
    parameters={
        "type": "object",
        "properties": {
            "title": {"type": "string", "description": "Todo item title"},
            "due_date": {
                "type": "string",
                "description": "Optional due date (ISO 8601)",
            },
        },
        "required": ["title"],
    },
    execute=_add_todo,
))

register(ToolDef(
    name="list_todos",
    description="List all items on the to-do list.",
    parameters={"type": "object", "properties": {}},
    execute=_list_todos,
))

register(ToolDef(
    name="complete_todo",
    description="Mark a to-do item as completed.",
    parameters={
        "type": "object",
        "properties": {
            "todo_id": {"type": "string", "description": "The ID of the todo to complete"},
        },
        "required": ["todo_id"],
    },
    execute=_complete_todo,
))
