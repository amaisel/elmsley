from elmsley.tools.base import ToolDef

_REGISTRY: dict[str, ToolDef] = {}


def register(tool: ToolDef) -> ToolDef:
    _REGISTRY[tool.name] = tool
    return tool


def get_tool(name: str) -> ToolDef | None:
    return _REGISTRY.get(name)


def get_all_tools() -> list[ToolDef]:
    return list(_REGISTRY.values())


def tools_as_json_schema() -> list[dict]:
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
    ]


# Import tool modules to trigger registration
from elmsley.tools import browse, calendar, files, gmail, search, todo  # noqa: E402, F401
