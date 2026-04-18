import asyncio

from elmsley.config import load_config
from elmsley.tools import register
from elmsley.tools.base import ToolDef


async def _execute(query: str, max_results: int = 5) -> str:
    def _search() -> str:
        from ddgs import DDGS

        results = list(DDGS().text(query, max_results=max_results))
        if not results:
            return "No results found."
        return "\n\n".join(
            f"{r['title']}\n{r['href']}\n{r['body']}"
            for r in results
        )

    cfg = load_config()
    timeout = cfg.tool_thread_timeout_s
    try:
        return await asyncio.wait_for(asyncio.to_thread(_search), timeout=timeout)
    except TimeoutError:
        return f"Error: web_search timed out after {timeout:.0f}s."


register(ToolDef(
    name="web_search",
    description=(
        "Search the web for current information. Use this for any question about "
        "recent events, live data, sports, news, or anything that may have changed "
        "since your training data."
    ),
    parameters={
        "type": "object",
        "properties": {
            "query": {"type": "string", "description": "The search query"},
            "max_results": {
                "type": "integer",
                "description": "Number of results to return (default 5)",
                "default": 5,
            },
        },
        "required": ["query"],
    },
    execute=_execute,
))
