from dataclasses import dataclass
from typing import Any, Awaitable, Callable


@dataclass
class ToolDef:
    name: str
    description: str
    parameters: dict[str, Any]  # JSON Schema object
    execute: Callable[..., Awaitable[str]]
