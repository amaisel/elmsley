"""browse_webpage must not reach the user's own machine or network.

It used to follow any URL and any redirect, so a page (or a planted
instruction) could point it at a router admin page, a local dev server or a
cloud metadata address, and read the answer back into the conversation.
"""

import httpx
import pytest

import elmsley.tools.browse as browse


@pytest.fixture
def server(monkeypatch):
    """A fake web: maps URL -> response, and records what was requested."""
    pages: dict[str, httpx.Response] = {}
    requested: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requested.append(str(request.url))
        return pages.get(str(request.url), httpx.Response(404))

    monkeypatch.setattr(
        browse, "_make_client",
        lambda: httpx.AsyncClient(transport=httpx.MockTransport(handler)),
    )
    public = {
        "example.com": "93.184.215.14",
        "evil.example": "93.184.215.15",
        "localhost": "127.0.0.1",
        "sneaky.example": "192.168.1.1",
    }

    async def resolve(host: str) -> list[str]:
        return [public.get(host, host)]

    monkeypatch.setattr(browse, "_resolve", resolve)
    return pages, requested


@pytest.mark.parametrize("url", [
    "http://127.0.0.1:5301/",
    "http://localhost/admin",
    "http://192.168.1.1/",
    "http://10.0.0.5/",
    "http://169.254.169.254/latest/meta-data/",
    "http://[::1]/",
    "http://[64:ff9b::7f00:1]/",  # NAT64 form of 127.0.0.1
    "http://[64:ff9b::c0a8:101]/",  # and of 192.168.1.1
    "http://[::127.0.0.1]/",
    "http://[fec0::1]/",
    "http://224.0.0.1/",
    "http://[ff0e::1]/",
    "http://sneaky.example/",  # a public name that resolves to a LAN address
    "file:///etc/passwd",
])
async def test_refuses_local_and_private_addresses(server, url):
    _, requested = server
    result = await browse._execute(url)
    assert requested == []
    assert "not allowed" in result.lower()


async def test_refuses_a_redirect_into_the_private_network(server):
    pages, requested = server
    pages["https://evil.example/go"] = httpx.Response(
        302, headers={"location": "http://192.168.1.1/admin"})
    result = await browse._execute("https://evil.example/go")
    assert requested == ["https://evil.example/go"]
    assert "not allowed" in result.lower()


async def test_follows_a_public_redirect(server):
    pages, _ = server
    pages["https://evil.example/go"] = httpx.Response(
        301, headers={"location": "https://example.com/page"})
    pages["https://example.com/page"] = httpx.Response(
        200, text="<p>Arrived</p>", headers={"content-type": "text/html"})
    assert "Arrived" in await browse._execute("https://evil.example/go")


async def test_nat64_form_of_a_public_address_is_allowed():
    assert await browse._check_public("http://[64:ff9b::808:808]/") == ["64:ff9b::808:808"]


async def test_connects_to_the_checked_address_with_the_original_name(monkeypatch):
    """The lookup is not repeated at connect time, so a rebinding name can't
    swap in a private address; Host and TLS still use the name."""
    lookups: list[str] = []
    sent: list[httpx.Request] = []

    async def resolve(host: str) -> list[str]:
        lookups.append(host)
        return ["2606:4700::1", "93.184.215.14"] if len(lookups) == 1 else ["127.0.0.1"]

    async def connect(self, request: httpx.Request) -> httpx.Response:
        sent.append(request)
        if len(sent) == 1:
            raise httpx.ConnectError("down")
        return httpx.Response(200, text="Hello", headers={"content-type": "text/plain"})

    monkeypatch.setattr(browse, "getproxies", dict)
    monkeypatch.setattr(browse, "_resolve", resolve)
    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", connect)
    assert await browse._execute("https://rebind.example/x") == "Hello"
    assert lookups == ["rebind.example"]
    assert [r.url.host for r in sent] == ["93.184.215.14", "2606:4700::1"]
    assert {r.headers["host"] for r in sent} == {"rebind.example"}
    assert {r.extensions["sni_hostname"] for r in sent} == {"rebind.example"}


async def test_stops_reading_a_huge_page(server):
    pages, _ = server
    pages["https://example.com/big"] = httpx.Response(
        200, text="<p>" + "x" * (browse._MAX_BYTES * 2) + "</p>",
        headers={"content-type": "text/html"})
    result = await browse._execute("https://example.com/big")
    assert len(result) <= browse._MAX_CONTENT_LENGTH
