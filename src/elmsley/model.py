import ast
import asyncio
import json
import logging
import re
import time
import uuid
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from elmsley.config import DEFAULT_MODEL, load_config
from elmsley.prompt_cache import TurnCache
from elmsley.types import Message, Role, ToolCall

logger = logging.getLogger("elmsley.model")

_loaded: dict[str, tuple[Any, Any]] = {}
_native_tool_support: dict[str, bool] = {}


_model_types: dict[str, str] = {}


def _config_model_type(model_id: str) -> str | None:
    """`model_type` from the model's config.json: a local folder, or the Hugging Face
    cache. Never touches the network; returns None if the config isn't on disk yet."""
    if not model_id:
        return None
    if model_id in _model_types:
        return _model_types[model_id]
    path = Path(model_id) / "config.json"
    if not path.is_file():
        try:
            from huggingface_hub import try_to_load_from_cache

            cached = try_to_load_from_cache(model_id, "config.json")
        except Exception:  # not a valid repo id, or huggingface_hub missing
            return None
        if not isinstance(cached, str):
            return None
        path = Path(cached)
    try:
        model_type = json.loads(path.read_text()).get("model_type")
    except (OSError, ValueError, AttributeError):
        return None
    if isinstance(model_type, str):
        _model_types[model_id] = model_type
        return model_type
    return None


def _is_gemma4(model_id: str) -> bool:
    """Gemma 4 is published as an mlx-vlm model and uses a non-JSON tool-call format;
    treat it as a distinct backend and force the prompt-injected tool-call path.
    Fine-tunes whose names don't say Gemma (Nemotron 3.5 Bolt E4B) are caught by
    their config's model_type."""
    lowered = (model_id or "").lower()
    if "gemma-4" in lowered or "gemma4" in lowered:
        return True
    return _config_model_type(model_id or "") == "gemma4"


def _fetch_config(model_id: str) -> None:
    """Download only config.json, so _is_gemma4 can route a model before its weights load."""
    if Path(model_id).is_dir():
        return
    try:
        from huggingface_hub import hf_hub_download

        hf_hub_download(model_id, "config.json")
    except Exception:
        logger.debug("could not fetch config.json for %s", model_id, exc_info=True)


# ─── Thinking-channel adapter ──────────────────────────────────────────────
#
# Different model families emit thinking in different formats:
#   Gemma 4:           <|channel>thought\n...\n<channel|>
#   Qwen 3:            <think>...</think>
#   GPT-OSS / harmony: <|channel|>analysis<|message|>...<|channel|>final<|message|>
#
# We translate all of them to a single canonical wire form before invoking
# on_token, so the CLI and SPA only need to know one pair of markers.

_CANONICAL_THINK_OPEN = "<redacted_thinking>"
_CANONICAL_THINK_CLOSE = "</redacted_thinking>"


@dataclass(frozen=True)
class ThinkingFormat:
    open: str
    close: str

    def strip(self, text: str) -> str:
        pattern = re.escape(self.open) + r".*?" + re.escape(self.close)
        return re.sub(pattern, "", text, flags=re.DOTALL)


_THINKING_FORMATS: dict[str, ThinkingFormat] = {
    "gemma4": ThinkingFormat(open="<|channel>thought", close="<channel|>"),
}


def _thinking_format_for(model_id: str) -> ThinkingFormat | None:
    if _is_gemma4(model_id):
        return _THINKING_FORMATS["gemma4"]
    return None


def _partial_suffix(s: str, needle: str) -> int:
    """Return the longest k such that s[-k:] is a prefix of needle (0 if none)."""
    max_len = min(len(needle) - 1, len(s))
    for length in range(max_len, 0, -1):
        if needle.startswith(s[-length:]):
            return length
    return 0


class _ThinkingTranslator:
    """Translates a native thinking format to the canonical wire form on a token stream.

    Buffers across token boundaries because markers can straddle them. `feed` may yield
    zero, one, or many output strings per call; `flush` is called at end-of-stream and
    will auto-close an unterminated thinking block so downstream UIs don't hang open.
    """

    def __init__(self, fmt: ThinkingFormat) -> None:
        self._open = fmt.open
        self._close = fmt.close
        self._buf = ""
        self._in_think = False

    def feed(self, chunk: str) -> Iterator[str]:
        self._buf += chunk
        while self._buf:
            needle = self._close if self._in_think else self._open
            idx = self._buf.find(needle)
            if idx == -1:
                partial = _partial_suffix(self._buf, needle)
                if partial > 0:
                    safe = self._buf[:-partial]
                    if safe:
                        yield safe
                    self._buf = self._buf[-partial:]
                    return
                yield self._buf
                self._buf = ""
                return
            pre = self._buf[:idx]
            if pre:
                yield pre
            yield _CANONICAL_THINK_CLOSE if self._in_think else _CANONICAL_THINK_OPEN
            self._buf = self._buf[idx + len(needle):]
            self._in_think = not self._in_think

    def flush(self) -> str:
        out = self._buf
        self._buf = ""
        if self._in_think:
            out += _CANONICAL_THINK_CLOSE
            self._in_think = False
        return out


_TOOL_INJECTION_PROMPT = """
## Tool Calling

To call a tool, respond with ONLY a `<tool_call>` block (nothing else on those lines):

<tool_call>
{{"name": "<tool_name>", "arguments": {{"param": "value"}}}}
</tool_call>

After the tool runs you will receive its output and should continue your response.
Never fabricate tool results.

## Available Tools

{schemas}"""


def _has_native_tool_support(tokenizer: Any, tools: list[dict]) -> bool:
    """True if the tokenizer's chat template natively injects tool schemas into the prompt."""
    test = [{"role": "user", "content": "x"}]
    try:
        with_tools = tokenizer.apply_chat_template(
            test, tools=tools, add_generation_prompt=True, tokenize=False,
        )
        without_tools = tokenizer.apply_chat_template(
            test, tools=None, add_generation_prompt=True, tokenize=False,
        )
        return with_tools != without_tools
    except Exception:
        return False


async def ensure_model_downloaded(model_id: str | None = None) -> str:
    model_id = model_id or DEFAULT_MODEL
    logger.info("Loading model: %s", model_id)
    await asyncio.to_thread(_load_model, model_id)
    logger.info("Model ready: %s", model_id)
    return model_id


def _load_model(model_id: str) -> tuple[Any, Any]:
    if model_id in _loaded:
        logger.info("reusing in-memory MLX model %s", model_id)
        return _loaded[model_id]

    if not _is_gemma4(model_id):
        _fetch_config(model_id)
    backend = "mlx_vlm" if _is_gemma4(model_id) else "mlx_lm"
    logger.info(
        "%s.load(%r) starting — weights compile/load can take several minutes; "
        "terminal may look idle until this returns.",
        backend,
        model_id,
    )
    if backend == "mlx_vlm":
        try:
            from mlx_vlm import load
        except ImportError as exc:
            raise ImportError(
                f"{model_id} needs mlx-vlm: uv sync --extra gemma"
            ) from exc
    else:
        from mlx_lm import load

    model, tokenizer = load(model_id)
    _loaded[model_id] = (model, tokenizer)
    logger.info("%s.load(%r) finished — model ready for inference", backend, model_id)
    return model, tokenizer


def format_messages(
    messages: list[Message], tools: list[dict], tokenizer: Any,
    model_id: str | None = None,
    enable_thinking: bool = True,
) -> str:
    tok_id: str = model_id or getattr(tokenizer, "name_or_path", "") or str(id(tokenizer))
    if _is_gemma4(tok_id):
        # Gemma 4's trained tool-call format (<|tool_call>call:name{args}) is not
        # compatible with our parser. Force the prompt-injection path so the model
        # emits <tool_call>{JSON}</tool_call> instead.
        native = False
    else:
        # A tool-free turn tells us nothing about the template's capabilities.
        if tools and tok_id not in _native_tool_support:
            _native_tool_support[tok_id] = _has_native_tool_support(tokenizer, tools)
        native = _native_tool_support.get(tok_id, False)

    chat_messages: list[dict[str, Any]] = []
    for m in messages:
        if m.role == Role.SYSTEM:
            content = m.content
            if not native and tools:
                content += _TOOL_INJECTION_PROMPT.format(schemas=json.dumps(tools, indent=2))
            chat_messages.append({"role": "system", "content": content})

        elif m.role == Role.USER:
            chat_messages.append({"role": "user", "content": m.content})

        elif m.role == Role.ASSISTANT:
            msg: dict[str, Any] = {"role": "assistant", "content": m.content or ""}
            if m.tool_calls and native:
                msg["tool_calls"] = [
                    {
                        "type": "function",
                        "id": tc.id,
                        # Templates differ (Qwen 3.5 and LFM iterate the arguments
                        # as a mapping; others call tojson), so pass the dict.
                        "function": {"name": tc.name, "arguments": tc.arguments},
                    }
                    for tc in m.tool_calls
                ]
            elif m.tool_calls and not native:
                tool_text = "\n".join(
                    (
                        "<tool_call>\n"
                        f'{{"name": "{tc.name}", "arguments": {json.dumps(tc.arguments)}}}'
                        "\n</tool_call>"
                    )
                    for tc in m.tool_calls
                )
                if m.content:
                    msg["content"] = (m.content + "\n" + tool_text).strip()
                else:
                    msg["content"] = tool_text
            chat_messages.append(msg)

        elif m.role == Role.TOOL:
            if native:
                chat_messages.append({
                    "role": "tool",
                    "content": m.content,
                    "tool_call_id": m.tool_call_id,
                })
            else:
                # Inject as user message so the model sees the result
                chat_messages.append({
                    "role": "user",
                    "content": f"<tool_result>\n{m.content}\n</tool_result>",
                })

    kwargs: dict[str, Any] = {
        "tools": tools if native else None,
        "add_generation_prompt": True,
        "tokenize": False,
    }
    try:
        return tokenizer.apply_chat_template(
            chat_messages, enable_thinking=enable_thinking, **kwargs,
        )
    except TypeError:
        return tokenizer.apply_chat_template(chat_messages, **kwargs)


# Kept for existing internal callers; new code should use format_messages.
_format_messages = format_messages


def _parse_tool_calls(
    raw_text: str,
    thinking_format: ThinkingFormat | None = None,
) -> tuple[str, list[ToolCall]]:
    tool_calls: list[ToolCall] = []

    # Strip thinking blocks before parsing — both the model-native form (if known)
    # and the canonical wire form (in case the stream was already translated).
    if thinking_format is not None:
        raw_text = thinking_format.strip(raw_text)
    raw_text = re.sub(
        re.escape(_CANONICAL_THINK_OPEN) + r".*?" + re.escape(_CANONICAL_THINK_CLOSE),
        "",
        raw_text,
        flags=re.DOTALL,
    ).strip()
    # Plain <think> blocks (Qwen 3 / 3.5, LFM). Chat templates that open the
    # think block in the generation prompt leave only the closing tag in the output.
    raw_text = re.sub(r"<think>.*?</think>", "", raw_text, flags=re.DOTALL)
    if "</think>" in raw_text:
        raw_text = raw_text.split("</think>", 1)[1]
    raw_text = raw_text.strip()

    def _add(name: str, arguments: Any) -> None:
        if name and isinstance(arguments, dict):
            tool_calls.append(ToolCall(id=uuid.uuid4().hex[:8], name=name, arguments=arguments))

    # 1. JSON: <tool_call>{"name": ..., "arguments": {...}}</tool_call>
    #    (Qwen 2.5 / 3, Hermes, and our prompt-injected format)
    json_pattern = r"<tool_call>\s*(\{.*?\})\s*</tool_call>"
    for match in re.findall(json_pattern, raw_text, re.DOTALL):
        try:
            data = json.loads(match)
            _add(data.get("name", ""), data.get("arguments", {}))
        except (json.JSONDecodeError, AttributeError):
            continue
    raw_text = re.sub(json_pattern, "", raw_text, flags=re.DOTALL)

    # 2. XML: <tool_call><function=name><parameter=k>v</parameter></function></tool_call>
    #    (Qwen 3.5, Qwen3-Coder)
    xml_pattern = r"<tool_call>\s*<function=([\w.-]+)>(.*?)</function>\s*</tool_call>"
    for name, body in re.findall(xml_pattern, raw_text, re.DOTALL):
        args: dict[str, Any] = {}
        for key, value in re.findall(r"<parameter=([\w.-]+)>(.*?)</parameter>", body, re.DOTALL):
            value = value.strip()
            try:
                args[key] = json.loads(value)
            except json.JSONDecodeError:
                args[key] = value
        _add(name, args)
    raw_text = re.sub(xml_pattern, "", raw_text, flags=re.DOTALL)

    # 3. Mistral: [TOOL_CALLS]name[ARGS]{...} (Ministral 3), or
    #    [TOOL_CALLS][{"name": ..., "arguments": {...}}] (older Mistral)
    if "[TOOL_CALLS]" in raw_text:
        head, _, rest = raw_text.partition("[TOOL_CALLS]")
        decoder = json.JSONDecoder()
        for chunk in rest.split("[TOOL_CALLS]"):
            chunk = chunk.strip()
            try:
                if "[ARGS]" in chunk:
                    name, _, args_text = chunk.partition("[ARGS]")
                    args_obj, _ = decoder.raw_decode(args_text.strip())
                    _add(name.strip(), args_obj)
                else:
                    calls_obj, _ = decoder.raw_decode(chunk)
                    for c in calls_obj if isinstance(calls_obj, list) else [calls_obj]:
                        _add(c.get("name", ""), c.get("arguments", {}))
            except (json.JSONDecodeError, AttributeError):
                continue
        raw_text = head

    # 4. Pythonic: <|tool_call_start|>[f(a="x"), g()]<|tool_call_end|> (LFM2 / 2.5)
    py_pattern = r"<\|tool_call_start\|>(.*?)<\|tool_call_end\|>"
    for body in re.findall(py_pattern, raw_text, re.DOTALL):
        try:
            tree = ast.parse(body.strip(), mode="eval").body
        except SyntaxError:
            continue
        for call in tree.elts if isinstance(tree, (ast.List, ast.Tuple)) else [tree]:
            if not isinstance(call, ast.Call):
                continue
            try:
                kwargs = {kw.arg: ast.literal_eval(kw.value) for kw in call.keywords if kw.arg}
            except ValueError:
                continue
            _add(ast.unparse(call.func), kwargs)
    raw_text = re.sub(py_pattern, "", raw_text, flags=re.DOTALL)

    content = raw_text.strip()
    return content, tool_calls


@dataclass(frozen=True)
class GenerationStats:
    """Only counters and elapsed seconds, never prompts or model state."""

    cold_start: bool
    ttft_s: float
    prefill_s: float | None
    decode_s: float
    prompt_tokens: int | None
    reused_tokens: int
    generated_tokens: int | None
    # True when the counts are estimates from text length (a cloud CLI backend
    # reports no usage), not the tokenizer's.
    tokens_estimated: bool = False


async def generate_response(
    messages: list[Message],
    tools: list[dict],
    model_id: str | None = None,
    max_tokens: int = 8192,
    on_token: Callable[[str], None] | None = None,
    generation_timeout_s: float | None = None,
    on_model_load_start: Callable[[], None] | None = None,
    enable_thinking: bool = True,
    prompt_cache: TurnCache | None = None,
    on_generation: Callable[[GenerationStats], None] | None = None,
) -> Message:
    started = time.perf_counter()
    cfg = load_config()
    model_id = model_id or cfg.model_id
    timeout = cfg.generation_timeout_s if generation_timeout_s is None else generation_timeout_s
    cold_start = model_id not in _loaded
    if on_model_load_start and cold_start:
        on_model_load_start()
    # Load in a worker thread so the asyncio loop keeps serving SSE (web UI) during HF/MLX load.
    model, tokenizer = await asyncio.to_thread(_load_model, model_id)

    prompt = _format_messages(
        messages, tools, tokenizer, model_id=model_id, enable_thinking=enable_thinking,
    )
    logger.info(
        "chat prompt built (%d chars); starting MLX stream_generate (timeout=%ss)",
        len(prompt),
        timeout if timeout else "off",
    )

    fmt = _thinking_format_for(model_id)

    # A timed-out worker can keep running. Publish its snapshot only after a
    # successful await, so a late callback cannot revive discarded state.
    pending = None
    if prompt_cache is not None and not _is_gemma4(model_id):
        pending = TurnCache(prompt_cache.entry)
        prompt_cache.entry = None

    def _run() -> tuple[str, GenerationStats]:
        if _is_gemma4(model_id):
            from mlx_vlm import stream_generate
        else:
            from mlx_lm import stream_generate

        tokens: list[str] = []
        in_tool_call = False
        first_token = None
        response = None
        translator = _ThinkingTranslator(fmt) if fmt else None

        def _emit(chunk: str) -> None:
            if not on_token or in_tool_call:
                return
            if translator is None:
                on_token(chunk)
                return
            for out in translator.feed(chunk):
                on_token(out)

        options, reused, warmed, warm_s = {"prompt": prompt}, 0, 0, 0.0
        if pending is not None:
            options, reused = pending.prepare(model, tokenizer, prompt, enable_thinking)
            warmed, warm_s = pending.prefilled
        for response in stream_generate(model, tokenizer, max_tokens=max_tokens, **options):
            token = response.text if hasattr(response, "text") else str(response)
            tokens.append(token)
            if first_token is None:
                first_token = time.perf_counter()
                logger.info("first MLX token received — reply is streaming to the UI")

            if on_token and not in_tool_call:
                acc = "".join(tokens)
                if "<tool_call>" in acc:
                    in_tool_call = True
                    if translator is not None:
                        leftover = translator.flush()
                        if leftover:
                            on_token(leftover)
                else:
                    _emit(token)

        if on_token and not in_tool_call and translator is not None:
            leftover = translator.flush()
            if leftover:
                on_token(leftover)

        finished = time.perf_counter()
        if first_token is None:
            # An empty stream is an empty reply, as before timing was recorded.
            first_token = finished
        processed = getattr(response, "prompt_tokens", None)
        rate = getattr(response, "prompt_tps", None)
        stats = GenerationStats(
            cold_start=cold_start,
            ttft_s=round(first_token - started, 4),
            prefill_s=(
                round(warm_s + processed / rate, 4) if processed is not None and rate else None
            ),
            decode_s=round(finished - first_token, 4),
            prompt_tokens=processed + reused + warmed if processed is not None else None,
            reused_tokens=reused,
            generated_tokens=getattr(response, "generation_tokens", None),
        )
        return "".join(tokens), stats

    try:
        if timeout and timeout > 0:
            raw_text, stats = await asyncio.wait_for(asyncio.to_thread(_run), timeout=timeout)
        else:
            raw_text, stats = await asyncio.to_thread(_run)
    except TimeoutError:
        logger.warning("generate_response timed out after %ss (model=%s)", timeout, model_id)
        return Message(
            role=Role.ASSISTANT,
            content=(
                f"[Error: generation timed out after {timeout:.0f}s. "
                "Try a shorter prompt, lower max_tokens, "
                "or increase generation_timeout_s in config.]"
            ),
            tool_calls=[],
        )
    except Exception as exc:
        logger.exception("generate_response failed (model=%s)", model_id)
        return Message(
            role=Role.ASSISTANT,
            content=f"[Error: model generation failed: {exc}]",
            tool_calls=[],
        )
    content, tool_calls = _parse_tool_calls(raw_text, thinking_format=fmt)
    if pending is not None:
        prompt_cache.entry = pending.entry
    if on_generation:
        on_generation(stats)
    logger.info(
        "generate_response done (model=%s, ~%d chars in raw output)",
        model_id,
        len(raw_text),
    )
    return Message(role=Role.ASSISTANT, content=content, tool_calls=tool_calls)


# Tells tracing this backend runs on this machine, so its calls cost nothing.
generate_response.elms_provider = "mlx"  # type: ignore[attr-defined]
