import socket

import httpx
import pytest

from app.config import Settings
from app.models import ParseError
from app.network import MAX_PAGE_BYTES, Network, PublicBackend, public_addresses
from app.security import checked_url, extract_share, identify, is_public_address


@pytest.mark.parametrize("url", [
    "http://127.0.0.1/", "http://169.254.169.254/latest/meta-data/", "https://douyin.com.evil.test/video/1",
    "https://evil.test/?x=douyin.com", "https://u:p@www.douyin.com/video/1", "file:///etc/passwd",
    "https://www.douyin.com:8080/video/1", "https://www.douyin.com\\@127.0.0.1/",
])
def test_reject_untrusted_urls(url):
    with pytest.raises(ParseError):
        checked_url(url)


@pytest.mark.parametrize("address", ["127.0.0.1", "10.0.0.2", "169.254.169.254", "::1", "::ffff:127.0.0.1", "100.64.0.1", "224.0.0.1", "ff02::1", "64:ff9b::7f00:1", "2002:7f00:1::"])
def test_private_networks_are_blocked(address):
    assert not is_public_address(address)


def test_full_share_text_and_exact_platform_detection():
    link = extract_share("分享作品 https://v.douyin.com/Abc123/ 复制此链接打开App")
    assert link.platform == "douyin"
    assert identify("https://www.douyin.com/discover?modal_id=7682785097179364069").post_id == "7682785097179364069"
    assert identify("https://www.xiaohongshu.com/explore/65a1b2c3d4e5f6a7b8c9d0e1?xsec_token=abc%3D").url.endswith("abc%3D")


async def test_redirect_to_private_or_unrelated_host_stops_before_request():
    requests = []
    def handler(request):
        requests.append(str(request.url))
        return httpx.Response(302, headers={"Location": "http://127.0.0.1/private"})
    network = Network(Settings(), httpx.MockTransport(handler))
    with pytest.raises(ParseError):
        await network.page("https://v.douyin.com/test/")
    assert len(requests) == 1
    await network.aclose()


async def test_dns_rebinding_mixed_answers_are_rejected(monkeypatch):
    import asyncio
    async def lookup(*args, **kwargs):
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("8.8.8.8", 443)), (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", 443))]
    monkeypatch.setattr(asyncio.get_running_loop(), "getaddrinfo", lookup)
    with pytest.raises(httpx.ConnectError):
        await public_addresses("www.douyin.com", 443)


async def test_network_backend_connects_to_resolved_ip_not_hostname(monkeypatch):
    calls = []
    async def lookup(*args):
        return ["8.8.8.8"]
    class Backend:
        async def connect_tcp(self, *args):
            calls.append(args)
            return "socket"
    monkeypatch.setattr("app.network.public_addresses", lookup)
    backend = PublicBackend()
    backend.backend = Backend()
    assert await backend.connect_tcp("www.douyin.com", 443) == "socket"
    assert calls[0][0] == "8.8.8.8"


async def test_page_body_is_bounded():
    network = Network(Settings(), httpx.MockTransport(lambda r: httpx.Response(200, content=b"x" * (MAX_PAGE_BYTES + 1))))
    with pytest.raises(ParseError, match="大小"):
        await network.page("https://www.douyin.com/")
    await network.aclose()
