from elmsley.model import (
    _CANONICAL_THINK_CLOSE,
    _CANONICAL_THINK_OPEN,
    _is_gemma4,
    _parse_tool_calls,
    _thinking_format_for,
    _ThinkingTranslator,
)


def test_tool_free_turn_does_not_disable_native_tools(monkeypatch):
    from unittest.mock import Mock

    from elmsley import model
    from elmsley.types import Message, Role

    monkeypatch.setattr(model, "_native_tool_support", {})
    tokenizer = Mock()
    tokenizer.apply_chat_template.side_effect = lambda *a, **kw: str(kw.get("tools"))
    messages = [Message(Role.USER, "Hi")]
    model._format_messages(messages, [], tokenizer, model_id="test")
    tools = [{"type": "function", "function": {"name": "read_email"}}]
    assert model._format_messages(messages, tools, tokenizer, model_id="test") == str(tools)


def test_parse_no_tool_calls():
    content, calls = _parse_tool_calls("Just a plain response.")
    assert content == "Just a plain response."
    assert calls == []


def test_parse_single_tool_call():
    raw = (
        'I will search for that.\n'
        '<tool_call>\n'
        '{"name": "web_search", "arguments": {"query": "weather today"}}\n'
        '</tool_call>'
    )
    content, calls = _parse_tool_calls(raw)
    assert content == "I will search for that."
    assert len(calls) == 1
    assert calls[0].name == "web_search"
    assert calls[0].arguments == {"query": "weather today"}
    assert len(calls[0].id) == 8


def test_parse_multiple_tool_calls():
    raw = (
        '<tool_call>\n'
        '{"name": "web_search", "arguments": {"query": "a"}}\n'
        '</tool_call>\n'
        '<tool_call>\n'
        '{"name": "browse_webpage", "arguments": {"url": "https://example.com"}}\n'
        '</tool_call>'
    )
    content, calls = _parse_tool_calls(raw)
    assert len(calls) == 2
    assert calls[0].name == "web_search"
    assert calls[1].name == "browse_webpage"


def test_parse_malformed_json():
    raw = '<tool_call>\n{not valid json}\n</tool_call>\nSome text.'
    content, calls = _parse_tool_calls(raw)
    assert calls == []
    assert "Some text." in content


def test_is_gemma4_matches_expected_ids():
    assert _is_gemma4("mlx-community/gemma-4-e4b-it-4bit")
    assert _is_gemma4("mlx-community/gemma-4-e2b-4bit")
    assert _is_gemma4("google/gemma-4-e4b-it")
    assert _is_gemma4("MLX-COMMUNITY/GEMMA4-FOO")


def test_is_gemma4_rejects_other_models():
    assert not _is_gemma4("mlx-community/phi-4-4bit")
    assert not _is_gemma4("mlx-community/Qwen3-4B-Instruct-2507-4bit")
    assert not _is_gemma4("mlx-community/gemma-3-9b-it-4bit")
    assert not _is_gemma4("")


# ─── Thinking format / translator ──────────────────────────────────────────


def test_thinking_format_for_gemma4_returns_native_markers():
    fmt = _thinking_format_for("mlx-community/gemma-4-e4b-it-4bit")
    assert fmt is not None
    assert fmt.open == "<|channel>thought"
    assert fmt.close == "<channel|>"


def test_thinking_format_for_unknown_model_returns_none():
    assert _thinking_format_for("mlx-community/something-new") is None
    assert _thinking_format_for("") is None


def test_thinking_format_strip_removes_single_block():
    fmt = _thinking_format_for("mlx-community/gemma-4-e4b-it-4bit")
    raw = "before<|channel>thought\nplanning...\n<channel|>after"
    assert fmt.strip(raw) == "beforeafter"


def test_thinking_format_strip_removes_multiple_blocks():
    fmt = _thinking_format_for("mlx-community/gemma-4-e4b-it-4bit")
    raw = "<|channel>thought\na\n<channel|>mid<|channel>thought\nb\n<channel|>end"
    assert fmt.strip(raw) == "midend"


def test_thinking_format_strip_handles_no_thinking_block():
    fmt = _thinking_format_for("mlx-community/gemma-4-e4b-it-4bit")
    assert fmt.strip("plain text") == "plain text"


def _drive(translator: _ThinkingTranslator, chunks: list[str]) -> str:
    out: list[str] = []
    for c in chunks:
        out.extend(translator.feed(c))
    out.append(translator.flush())
    return "".join(out)


def test_translator_passes_through_when_no_markers():
    fmt = _thinking_format_for("mlx-community/gemma-4-e4b-it-4bit")
    tr = _ThinkingTranslator(fmt)
    assert _drive(tr, ["hello ", "world"]) == "hello world"


def test_translator_translates_complete_block_in_one_chunk():
    fmt = _thinking_format_for("mlx-community/gemma-4-e4b-it-4bit")
    tr = _ThinkingTranslator(fmt)
    raw = "pre<|channel>thought\nplan\n<channel|>post"
    assert _drive(tr, [raw]) == (
        f"pre{_CANONICAL_THINK_OPEN}\nplan\n{_CANONICAL_THINK_CLOSE}post"
    )


def test_translator_buffers_marker_split_across_chunks():
    """The open marker arrives one character at a time — the translator must not leak any
    of the marker's characters as visible text."""
    fmt = _thinking_format_for("mlx-community/gemma-4-e4b-it-4bit")
    tr = _ThinkingTranslator(fmt)
    chunks = list("pre<|channel>thought\nbody<channel|>after")
    assert _drive(tr, chunks) == (
        f"pre{_CANONICAL_THINK_OPEN}\nbody{_CANONICAL_THINK_CLOSE}after"
    )


def test_translator_handles_multiple_consecutive_blocks():
    fmt = _thinking_format_for("mlx-community/gemma-4-e4b-it-4bit")
    tr = _ThinkingTranslator(fmt)
    raw = (
        "<|channel>thought\nA\n<channel|>mid"
        "<|channel>thought\nB\n<channel|>tail"
    )
    out = _drive(tr, [raw])
    assert out == (
        f"{_CANONICAL_THINK_OPEN}\nA\n{_CANONICAL_THINK_CLOSE}mid"
        f"{_CANONICAL_THINK_OPEN}\nB\n{_CANONICAL_THINK_CLOSE}tail"
    )


def test_translator_flush_closes_unterminated_thinking():
    """If the stream cuts off mid-thinking we still emit a close so the UI doesn't hang."""
    fmt = _thinking_format_for("mlx-community/gemma-4-e4b-it-4bit")
    tr = _ThinkingTranslator(fmt)
    out = _drive(tr, ["<|channel>thought\nincomplete"])
    assert out.startswith(_CANONICAL_THINK_OPEN)
    assert out.endswith(_CANONICAL_THINK_CLOSE)
    assert "incomplete" in out


def test_parse_tool_calls_strips_gemma_thinking_when_format_given():
    fmt = _thinking_format_for("mlx-community/gemma-4-e4b-it-4bit")
    raw = (
        "<|channel>thought\nlet me think\n<channel|>"
        '<tool_call>\n{"name": "x", "arguments": {}}\n</tool_call>'
    )
    content, calls = _parse_tool_calls(raw, thinking_format=fmt)
    assert content == ""
    assert len(calls) == 1
    assert calls[0].name == "x"
    assert not _is_gemma4(None)  # type: ignore[arg-type]


def test_parse_qwen35_xml_tool_calls_after_think():
    raw = (
        "The user wants a todo added.\n</think>\n\n"
        "<tool_call>\n<function=add_todo>\n<parameter=title>\nset up Tailscale\n</parameter>\n"
        "</function>\n</tool_call>\n"
        "<tool_call>\n<function=list_todos>\n</function>\n</tool_call>"
    )
    content, calls = _parse_tool_calls(raw)
    assert [c.name for c in calls] == ["add_todo", "list_todos"]
    assert calls[0].arguments == {"title": "set up Tailscale"}
    assert calls[1].arguments == {}
    assert content == ""


def test_parse_xml_parameter_json_values():
    raw = (
        "<tool_call><function=read_emails><parameter=max_results>5</parameter>"
        "<parameter=query>is:unread</parameter></function></tool_call>"
    )
    _, calls = _parse_tool_calls(raw)
    assert calls[0].arguments == {"max_results": 5, "query": "is:unread"}


def test_parse_mistral_tool_calls():
    _, calls = _parse_tool_calls('[TOOL_CALLS]add_todo[ARGS]{"title": "Set up Tailscale"}')
    assert len(calls) == 1
    assert calls[0].name == "add_todo"
    assert calls[0].arguments == {"title": "Set up Tailscale"}

    content, calls = _parse_tool_calls(
        'Sure.[TOOL_CALLS][{"name": "web_search", "arguments": {"query": "a"}}]'
    )
    assert content == "Sure."
    assert calls[0].name == "web_search"

    _, calls = _parse_tool_calls(
        '[TOOL_CALLS]add_todo[ARGS]{"title": "a"}[TOOL_CALLS]list_todos[ARGS]{}'
    )
    assert [c.name for c in calls] == ["add_todo", "list_todos"]


def test_parse_lfm_pythonic_tool_calls():
    raw = (
        "<think>\nNeed add_todo then list_todos.\n</think>\n"
        '<|tool_call_start|>[add_todo(title="set up Tailscale"), list_todos()]<|tool_call_end|>'
    )
    content, calls = _parse_tool_calls(raw)
    assert [c.name for c in calls] == ["add_todo", "list_todos"]
    assert calls[0].arguments == {"title": "set up Tailscale"}
    assert content == ""


def test_parse_strips_plain_think_block():
    content, calls = _parse_tool_calls("<think>pondering</think>Hello there.")
    assert calls == []
    assert content == "Hello there."
