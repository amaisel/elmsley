import asyncio
import json
import re
import uuid
from collections.abc import Callable
from typing import Any

from elmsley.config import DEFAULT_MODEL, load_config
from elmsley.types import Message, Role, ToolCall

_loaded: dict[str, tuple[Any, Any]] = {}


async def ensure_model_downloaded(model_id: str | None = None) -> str:
    model_id = model_id or DEFAULT_MODEL
    print(f"Loading model: {model_id} ...")
    await asyncio.to_thread(_load_model, model_id)
    print("Model ready.")
    return model_id


def _load_model(model_id: str) -> tuple[Any, Any]:
    if model_id in _loaded:
        return _loaded[model_id]

    from mlx_lm import load

    model, tokenizer = load(model_id)
    _loaded[model_id] = (model, tokenizer)
    return model, tokenizer


def _format_messages(
    messages: list[Message], tools: list[dict], tokenizer: Any
) -> str:
    chat_messages = []
    for m in messages:
        msg: dict[str, Any] = {"role": m.role.value, "content": m.content}
        if m.tool_calls:
            msg["tool_calls"] = [
                {
                    "type": "function",
                    "id": tc.id,
                    "function": {"name": tc.name, "arguments": json.dumps(tc.arguments)},
                }
                for tc in m.tool_calls
            ]
        if m.tool_call_id:
            msg["tool_call_id"] = m.tool_call_id
        chat_messages.append(msg)

    kwargs: dict[str, Any] = {
        "tools": tools or None,
        "add_generation_prompt": True,
        "tokenize": False,
    }
    # Qwen3 defaults to thinking mode; disable it for faster, direct responses
    try:
        return tokenizer.apply_chat_template(chat_messages, enable_thinking=False, **kwargs)
    except TypeError:
        return tokenizer.apply_chat_template(chat_messages, **kwargs)


def _parse_tool_calls(raw_text: str) -> tuple[str, list[ToolCall]]:
    tool_calls: list[ToolCall] = []

    # Strip Qwen3 thinking blocks before parsing
    raw_text = re.sub(r"<think>.*?</think>", "", raw_text, flags=re.DOTALL).strip()

    pattern = r"<tool_call>\s*(\{.*?\})\s*</tool_call>"
    matches = re.findall(pattern, raw_text, re.DOTALL)

    for match in matches:
        try:
            data = json.loads(match)
            tool_calls.append(ToolCall(
                id=uuid.uuid4().hex[:8],
                name=data.get("name", ""),
                arguments=data.get("arguments", {}),
            ))
        except (json.JSONDecodeError, KeyError):
            continue

    # Strip tool call tags from the text to get the plain content
    content = re.sub(pattern, "", raw_text, flags=re.DOTALL).strip()
    return content, tool_calls


async def generate_response(
    messages: list[Message],
    tools: list[dict],
    model_id: str | None = None,
    on_token: Callable[[str], None] | None = None,
) -> Message:
    model_id = model_id or load_config().model_id
    model, tokenizer = _load_model(model_id)

    prompt = _format_messages(messages, tools, tokenizer)

    def _run() -> str:
        from mlx_lm import stream_generate

        tokens: list[str] = []
        streaming = True  # stop streaming to user when a tool call or think block starts

        for response in stream_generate(model, tokenizer, prompt=prompt, max_tokens=4096):
            token = response.text if hasattr(response, "text") else str(response)
            tokens.append(token)

            if on_token and streaming:
                acc = "".join(tokens)
                if "<tool_call>" in acc or "<think>" in acc:
                    streaming = False  # suppress remainder — tool/think output shown separately
                else:
                    on_token(token)

        return "".join(tokens)

    raw_text = await asyncio.to_thread(_run)
    content, tool_calls = _parse_tool_calls(raw_text)
    return Message(role=Role.ASSISTANT, content=content, tool_calls=tool_calls)
