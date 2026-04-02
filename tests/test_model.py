from elmsley.model import _parse_tool_calls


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
