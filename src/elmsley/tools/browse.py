import asyncio
import ipaddress
import socket
from urllib.parse import urljoin, urlsplit
from urllib.request import getproxies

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


class _PinnedTransport(httpx.AsyncHTTPTransport):
    """Connects to the addresses _check_public approved, so a name that resolves
    differently a moment later (DNS rebinding) can't redirect the request. TLS
    is still verified against the name in the URL."""

    def __init__(self) -> None:
        # No kept-alive connections: the pool is keyed by address, and two names
        # can share one, which would skip the second name's certificate check.
        super().__init__(limits=httpx.Limits(max_keepalive_connections=0))

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        host = request.url.raw_host.decode("ascii")
        failed: httpx.ConnectError | httpx.ConnectTimeout | None = None
        for address in request.extensions["checked_addresses"][:3]:  # each try has its own timeout
            try:
                return await super().handle_async_request(httpx.Request(
                    request.method,
                    request.url.copy_with(host=address),
                    headers=request.headers,  # keeps the original Host
                    stream=request.stream,
                    extensions={**request.extensions, "sni_hostname": host},
                ))
            except (httpx.ConnectError, httpx.ConnectTimeout) as e:
                failed = e
        raise failed or httpx.ConnectError(f"no address for {host}")


def _make_client() -> httpx.AsyncClient:
    # A proxy looks names up itself, so there is no address to pin: behind one,
    # the check below covers only what this machine resolved.
    proxied = any(getproxies().get(scheme) for scheme in ("http", "https", "all"))
    return httpx.AsyncClient(
        timeout=_TIMEOUT,
        headers={"User-Agent": _USER_AGENT},
        transport=None if proxied else _PinnedTransport(),
    )


async def _resolve(host: str) -> list[str]:
    infos = await asyncio.get_running_loop().getaddrinfo(host, None, type=socket.SOCK_STREAM)
    return [info[4][0] for info in infos]


_NAT64 = ipaddress.ip_network("64:ff9b::/96")
_IPV4_COMPATIBLE = ipaddress.ip_network("::/96")


def _is_public(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    if isinstance(ip, ipaddress.IPv6Address):
        if ip in _NAT64:  # carries an IPv4 address: judge that one
            return _is_public(ipaddress.IPv4Address(int(ip) & 0xFFFFFFFF))
        if ip in _IPV4_COMPATIBLE or ip.is_site_local:
            return False
    return ip.is_global and not ip.is_multicast


async def _check_public(url: str) -> list[str]:
    """Refuse anything but http(s) to a host whose every address is public.
    Returns those addresses, IPv4 first.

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
        if not _is_public(ip):
            raise _Refused(f"{parts.hostname} is a local or private address ({ip}); not allowed")
    return sorted(addresses, key=lambda address: ":" in address)


async def _fetch(client: httpx.AsyncClient, url: str) -> tuple[str, str]:
    """GET url, following redirects by hand so each hop is checked.
    Returns (content_type, body text), reading at most _MAX_BYTES."""
    for _ in range(_MAX_REDIRECTS + 1):
        addresses = await _check_public(url)
        async with client.stream(
            "GET", url, extensions={"checked_addresses": addresses},
        ) as resp:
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
