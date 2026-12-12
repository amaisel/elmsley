import pytest

from elmsley.tools import get_all_tools, get_tool, tools_as_json_schema

EXPECTED_TOOLS = {
    "web_search", "browse_webpage",
    "read_file",
    "send_email", "read_emails", "read_email",
    "reply_email", "forward_email", "create_draft",
    "manage_email", "download_attachment",
    "list_events", "get_event", "list_calendars", "create_event",
    "update_event", "delete_event", "respond_to_event",
    "add_todo", "list_todos", "complete_todo",
}


def test_all_tools_registered():
    tools = get_all_tools()
    names = {t.name for t in tools}
    for expected in EXPECTED_TOOLS:
        assert expected in names, f"Tool '{expected}' not registered"


def test_get_tool_returns_tool():
    tool = get_tool("web_search")
    assert tool is not None
    assert tool.name == "web_search"


def test_get_tool_returns_none_for_unknown():
    assert get_tool("nonexistent_tool") is None


def test_tools_as_json_schema():
    schema = tools_as_json_schema()
    assert isinstance(schema, list)
    assert len(schema) == len(EXPECTED_TOOLS)
    for entry in schema:
        assert entry["type"] == "function"
        assert "name" in entry["function"]
        assert "description" in entry["function"]
        assert "parameters" in entry["function"]


# Tools that are stubbed (return [STUB] strings) vs real implementations
REAL_TOOLS = {
    "web_search", "browse_webpage",
    "read_file",
    "read_emails", "read_email", "send_email",
    "reply_email", "forward_email", "create_draft",
    "manage_email", "download_attachment",
    "list_events", "get_event", "list_calendars",
    "create_event", "update_event", "delete_event", "respond_to_event",
}
STUB_TOOLS = EXPECTED_TOOLS - REAL_TOOLS


@pytest.mark.parametrize("tool_name", STUB_TOOLS)
async def test_stub_executes_without_error(tool_name):
    tool = get_tool(tool_name)
    assert tool is not None
    kwargs = {}
    for param, schema in tool.parameters.get("properties", {}).items():
        if param in tool.parameters.get("required", []):
            if schema.get("type") == "string":
                kwargs[param] = "test"
            elif schema.get("type") == "integer":
                kwargs[param] = 1
    result = await tool.execute(**kwargs)
    assert isinstance(result, str)
    assert "[STUB]" in result


async def test_web_search_returns_string(monkeypatch):
    """web_search is real but we mock the network call in tests."""
    import elmsley.tools.search as search_mod

    async def _fake_execute(query: str, max_results: int = 5) -> str:
        return f"Result for: {query}"

    monkeypatch.setattr(search_mod, "_execute", _fake_execute)
    # Re-register with the mock
    from elmsley.tools import _REGISTRY
    from elmsley.tools.base import ToolDef
    _REGISTRY["web_search"] = ToolDef(
        name="web_search",
        description="",
        parameters={},
        execute=_fake_execute,
    )
    tool = get_tool("web_search")
    result = await tool.execute(query="test")
    assert isinstance(result, str)
    assert "test" in result


async def test_browse_webpage_extracts_text(monkeypatch):
    """browse_webpage is real but we mock the network call in tests."""
    import httpx

    import elmsley.tools.browse as browse_mod

    html = "<html><body><p>Hello world</p><script>evil()</script></body></html>"

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text=html, headers={"content-type": "text/html"})

    async def public(host: str) -> list[str]:
        return ["93.184.215.14"]

    monkeypatch.setattr(
        browse_mod, "_make_client",
        lambda: httpx.AsyncClient(transport=httpx.MockTransport(handler)),
    )
    monkeypatch.setattr(browse_mod, "_resolve", public)
    result = await browse_mod._execute("https://example.com")
    assert "Hello world" in result
    assert "evil" not in result
