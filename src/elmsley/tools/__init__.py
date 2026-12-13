from elmsley.tools.base import ToolDef

_REGISTRY: dict[str, ToolDef] = {}


def register(tool: ToolDef) -> ToolDef:
    _REGISTRY[tool.name] = tool
    return tool


def get_tool(name: str) -> ToolDef | None:
    return _REGISTRY.get(name)


def get_all_tools() -> list[ToolDef]:
    return list(_REGISTRY.values())


def tools_as_json_schema(allowed_tools: frozenset[str] | None = None) -> list[dict]:
    return [
        {
            "type": "function",
            "function": {
                "name": t.name,
                "description": t.description,
                "parameters": t.parameters,
            },
        }
        for t in _REGISTRY.values()
        if (allowed_tools is None or t.name in allowed_tools)
        and (t.available is None or t.available())
    ]


def unavailable_tools() -> frozenset[str]:
    """Registered tools that are switched off right now, e.g. notes with no index."""
    return frozenset(
        t.name for t in _REGISTRY.values() if t.available is not None and not t.available()
    )


# Import tool modules to trigger registration
from elmsley.tools import (  # noqa: E402, F401
    browse,
    calendar,
    files,
    gmail,
    notes,
    search,
    todo,
)
