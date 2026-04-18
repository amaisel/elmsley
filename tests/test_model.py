from elmsley.model import _is_gemma4, _parse_tool_calls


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
    assert not _is_gemma4(None)  # type: ignore[arg-type]
