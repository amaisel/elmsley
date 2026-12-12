"""A local to-do list, stored as JSON in Elms's config folder.

Replies match the eval fixture (src/elmsley/evals/world.py), so the evals
exercise the same wording the model sees in use.
"""

import asyncio
import json
import os
import tempfile
from pathlib import Path
from typing import Any

from elmsley import config
from elmsley.tools import register
from elmsley.tools.base import ToolDef

_lock = asyncio.Lock()


def _path() -> Path:
    return config.CONFIG_DIR / "todos.json"


def _load() -> dict[str, Any]:
    try:
        data = json.loads(_path().read_text())
    except FileNotFoundError:
        return {"next_id": 1, "todos": []}
    data.setdefault("next_id", len(data.get("todos", [])) + 1)
    data.setdefault("todos", [])
    return data


def _save(data: dict[str, Any]) -> None:
    path = _path()
    path.parent.mkdir(parents=True, exist_ok=True)
    # Write a temp file and rename over the list, so a crash mid-write can't
    # leave it half written.
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".todos-", suffix=".json")
    with os.fdopen(fd, "w") as f:
        json.dump(data, f, indent=2)
    os.replace(tmp, path)


async def _add_todo(title: str, due_date: str | None = None) -> str:
    async with _lock:
        data = _load()
        todo_id = f"t{data['next_id']}"
        data["next_id"] += 1
        data["todos"].append({"id": todo_id, "title": title, "due_date": due_date, "done": False})
        _save(data)
    return f"Todo added: {title} (ID: {todo_id})"


async def _list_todos() -> str:
    todos = _load()["todos"]
    if not todos:
        return "No todos found."
    return "\n".join(
        f"[{'x' if t['done'] else ' '}] {t['id']}: {t['title']}"
        + (f" (due {t['due_date']})" if t.get("due_date") else "")
        for t in todos
    )


async def _complete_todo(todo_id: str) -> str:
    async with _lock:
        data = _load()
        todo = next((t for t in data["todos"] if t["id"] == str(todo_id)), None)
        if todo is None:
            return f"Error: no todo {todo_id}"
        todo["done"] = True
        _save(data)
    return f"Completed: {todo['title']}"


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
