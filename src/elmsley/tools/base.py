from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any


@dataclass
class ToolDef:
    name: str
    description: str
    parameters: dict[str, Any]  # JSON Schema object
    execute: Callable[..., Awaitable[str]]
    # Offered to the model only while this returns True (None: always).
    available: Callable[[], bool] | None = None
