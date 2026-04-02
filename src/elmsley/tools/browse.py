import asyncio

import httpx
from bs4 import BeautifulSoup

from elmsley.tools import register
from elmsley.tools.base import ToolDef

_TIMEOUT = 15.0
_MAX_CONTENT_LENGTH = 50_000  # characters, not bytes


def _html_to_text(html: str) -> str:
    soup = BeautifulSoup(html, "html.parser")

    # Remove non-content elements
    for tag in soup(["script", "style", "nav", "footer", "header", "aside", "noscript"]):
        tag.decompose()

    text = soup.get_text(separator="\n", strip=True)

    # Collapse runs of blank lines
    lines = [line for line in text.splitlines() if line.strip()]
    return "\n".join(lines)


async def _execute(url: str) -> str:
    async with httpx.AsyncClient(
        follow_redirects=True,
        timeout=_TIMEOUT,
        headers={"User-Agent": "Elms/0.1 (AI assistant, +https://github.com/elmsley)"},
    ) as client:
        resp = await client.get(url)
        resp.raise_for_status()

    content_type = resp.headers.get("content-type", "")
    if "text/html" not in content_type and "text/plain" not in content_type:
        return f"Non-text content ({content_type}). Cannot extract text."

    text = resp.text[:_MAX_CONTENT_LENGTH]
    if "text/html" in content_type:
        text = _html_to_text(text)

    if not text.strip():
        return "Page returned no readable text content."

    return text


register(ToolDef(
    name="browse_webpage",
    description="Fetch and read the content of a webpage.",
    parameters={
        "type": "object",
        "properties": {
            "url": {"type": "string", "description": "The URL to fetch"},
        },
        "required": ["url"],
    },
    execute=_execute,
))
