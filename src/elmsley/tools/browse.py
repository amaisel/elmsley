import asyncio
import ipaddress
import socket
from urllib.parse import urljoin, urlsplit

import httpx
from bs4 import BeautifulSoup

from elmsley.tools import register
from elmsley.tools.base import ToolDef

_TIMEOUT = 15.0
_MAX_CONTENT_LENGTH = 50_000  # characters of extracted text
_MAX_BYTES = 2_000_000  # stop downloading a page past this
_MAX_REDIRECTS = 5
_USER_AGENT = "Elms/0.1 (AI assistant, +https://github.com/amaisel/elmsley)"


class _Refused(Exception):
    pass


def _html_to_text(html: str) -> str:
    soup = BeautifulSoup(html, "html.parser")

    # Remove non-content elements
    for tag in soup(["script", "style", "nav", "footer", "header", "aside", "noscript"]):
        tag.decompose()

    text = soup.get_text(separator="\n", strip=True)

    # Collapse runs of blank lines
    lines = [line for line in text.splitlines() if line.strip()]
    return "\n".join(lines)


def _make_client() -> httpx.AsyncClient:
    return httpx.AsyncClient(timeout=_TIMEOUT, headers={"User-Agent": _USER_AGENT})


async def _resolve(host: str) -> list[str]:
    infos = await asyncio.get_running_loop().getaddrinfo(host, None, type=socket.SOCK_STREAM)
    return [info[4][0] for info in infos]


async def _check_public(url: str) -> None:
    """Refuse anything but http(s) to a host whose every address is public.

    Without this, a page or a planted instruction could point the fetch at the
    user's router, a local dev server or a cloud metadata address and read the
    answer back. Checked again on every redirect hop.
    """
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise _Refused(f"only http(s) URLs are allowed, not {url!r}")
    try:
        addresses = await _resolve(parts.hostname)
    except OSError as e:
        raise _Refused(f"could not resolve {parts.hostname}: {e}") from e
    for address in addresses:
        ip = ipaddress.ip_address(address.split("%", 1)[0])
        if not ip.is_global:
            raise _Refused(f"{parts.hostname} is a local or private address ({ip}); not allowed")


async def _fetch(client: httpx.AsyncClient, url: str) -> tuple[str, str]:
    """GET url, following redirects by hand so each hop is checked.
    Returns (content_type, body text), reading at most _MAX_BYTES."""
    for _ in range(_MAX_REDIRECTS + 1):
        await _check_public(url)
        async with client.stream("GET", url) as resp:
            if resp.is_redirect and "location" in resp.headers:
                url = urljoin(url, resp.headers["location"])
                continue
            resp.raise_for_status()
            chunks: list[bytes] = []
            size = 0
            async for chunk in resp.aiter_bytes():
                chunks.append(chunk)
                size += len(chunk)
                if size >= _MAX_BYTES:
                    break
            body = b"".join(chunks)[:_MAX_BYTES]
            encoding = resp.encoding or "utf-8"
            return resp.headers.get("content-type", ""), body.decode(encoding, errors="replace")
    raise _Refused(f"more than {_MAX_REDIRECTS} redirects")


async def _execute(url: str) -> str:
    try:
        async with _make_client() as client:
            content_type, text = await _fetch(client, url)
    except _Refused as e:
        return f"Not allowed: {e}"

    if "text/html" not in content_type and "text/plain" not in content_type:
        return f"Non-text content ({content_type}). Cannot extract text."

    if "text/html" in content_type:
        text = _html_to_text(text)
    text = text[:_MAX_CONTENT_LENGTH]

    if not text.strip():
        return "Page returned no readable text content."

    return text


register(ToolDef(
    name="browse_webpage",
    description="Fetch and read the content of a public webpage.",
    parameters={
        "type": "object",
        "properties": {
            "url": {"type": "string", "description": "The URL to fetch"},
        },
        "required": ["url"],
    },
    execute=_execute,
))
