"""A local to-do list, stored as JSON in Elms's config folder.

Replies match the eval fixture (src/elmsley/evals/world.py), so the evals
exercise the same wording the model sees in use.
"""

import asyncio
import fcntl
import json
import os
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from elmsley import config
from elmsley.tools import register
from elmsley.tools.base import ToolDef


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


@contextmanager
def _locked_todos() -> Iterator[dict[str, Any]]:
    """Serialize the entire read-modify-write across CLI and server processes."""
    config.CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    # Use a stable file because _save replaces the JSON file on every write.
    with (config.CONFIG_DIR / "todos.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield _load()


def _save(data: dict[str, Any]) -> None:
    path = _path()
    # Write a temp file and rename over the list, so a crash mid-write can't
    # leave it half written.
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".todos-", suffix=".json")
    with os.fdopen(fd, "w") as f:
        json.dump(data, f, indent=2)
    os.replace(tmp, path)


def _add_todo_sync(title: str, due_date: str | None) -> str:
    with _locked_todos() as data:
        todo_id = f"t{data['next_id']}"
        data["next_id"] += 1
        data["todos"].append({"id": todo_id, "title": title, "due_date": due_date, "done": False})
        _save(data)
    return f"Todo added: {title} (ID: {todo_id})"


async def _add_todo(title: str, due_date: str | None = None) -> str:
    return await asyncio.to_thread(_add_todo_sync, title, due_date)


async def _list_todos() -> str:
    todos = (await asyncio.to_thread(_load))["todos"]
    if not todos:
        return "No todos found."
    return "\n".join(
        f"[{'x' if t['done'] else ' '}] {t['id']}: {t['title']}"
        + (f" (due {t['due_date']})" if t.get("due_date") else "")
        for t in todos
    )


def _complete_todo_sync(todo_id: str) -> str:
    with _locked_todos() as data:
        todo = next((t for t in data["todos"] if t["id"] == str(todo_id)), None)
        if todo is None:
            return f"Error: no todo {todo_id}"
        todo["done"] = True
        _save(data)
    return f"Completed: {todo['title']}"


async def _complete_todo(todo_id: str) -> str:
    return await asyncio.to_thread(_complete_todo_sync, todo_id)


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
