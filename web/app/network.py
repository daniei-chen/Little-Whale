"""Bounded page fetches and unbuffered media, with DNS-rebinding protection."""
import asyncio
import socket
import ssl
from contextlib import asynccontextmanager
from urllib.parse import urljoin

import httpcore
import httpx

from .config import MOBILE_UA, Settings
from .models import ParseError
from .security import checked_url, is_public_address

MAX_PAGE_BYTES = 4 * 1024 * 1024


async def public_addresses(host: str, port: int) -> list[str]:
    try:
        rows = await asyncio.wait_for(
            asyncio.get_running_loop().getaddrinfo(host, port, type=socket.SOCK_STREAM), 6
        )
    except (OSError, TimeoutError):
        raise httpx.ConnectError("DNS lookup failed") from None
    addresses = list(dict.fromkeys(row[4][0] for row in rows))
    if not addresses or not all(is_public_address(ip) for ip in addresses):
        raise httpx.ConnectError("Non-public destination blocked")
    return addresses


class PublicBackend(httpcore.AsyncNetworkBackend):
    def __init__(self):
        self.backend = httpcore.AnyIOBackend()

    async def connect_tcp(self, host, port, timeout=None, local_address=None, socket_options=None):
        try:
            async with asyncio.timeout(timeout or 7):
                addresses = await public_addresses(host, port)
                last = None
                for address in addresses:
                    try:
                        # Pin the validated IP; httpcore retains the origin's
                        # hostname for its pool key, TLS certificate and SNI.
                        return await self.backend.connect_tcp(
                            address, port, timeout, local_address, socket_options
                        )
                    except (OSError, httpcore.ConnectError, httpcore.ConnectTimeout) as exc:
                        last = exc
                raise httpx.ConnectError("Public destination unreachable") from last
        except TimeoutError as exc:
            raise httpcore.ConnectTimeout("Connection deadline exceeded") from exc

    async def connect_unix_socket(self, *args, **kwargs):
        raise httpx.ConnectError("Unix sockets disabled")

    async def sleep(self, seconds):
        await asyncio.sleep(seconds)


class CoreStream(httpx.AsyncByteStream):
    def __init__(self, stream):
        self.stream = stream

    async def __aiter__(self):
        async for chunk in self.stream:
            yield chunk

    async def aclose(self):
        await self.stream.aclose()


class PublicTransport(httpx.AsyncBaseTransport):
    def __init__(self):
        self.pool = httpcore.AsyncConnectionPool(
            ssl_context=ssl.create_default_context(),
            network_backend=PublicBackend(),
            max_connections=24,
            max_keepalive_connections=12,
            retries=0,
        )

    async def handle_async_request(self, request):
        try:
            response = await self.pool.handle_async_request(httpcore.Request(
                method=request.method,
                url=httpcore.URL(
                    scheme=request.url.raw_scheme, host=request.url.raw_host,
                    port=request.url.port, target=request.url.raw_path,
                ),
                headers=request.headers.raw, content=request.stream, extensions=request.extensions,
            ))
            return httpx.Response(
                response.status, headers=response.headers, stream=CoreStream(response.stream),
                extensions=response.extensions,
            )
        except httpcore.TimeoutException as exc:
            raise httpx.ReadTimeout("Upstream timeout", request=request) from exc
        except httpcore.NetworkError as exc:
            raise httpx.ConnectError("Upstream network error", request=request) from exc
        except httpcore.ProtocolError as exc:
            raise httpx.RemoteProtocolError("Upstream protocol error", request=request) from exc

    async def aclose(self):
        await self.pool.aclose()


class Network:
    def __init__(self, settings: Settings, transport=None):
        self.settings = settings
        self.client = httpx.AsyncClient(
            transport=transport if transport is not None else PublicTransport(),
            trust_env=False, follow_redirects=False,
            headers={"User-Agent": MOBILE_UA, "Accept-Encoding": "gzip, deflate"},
            timeout=httpx.Timeout(settings.request_timeout, connect=7),
        )

    @asynccontextmanager
    async def open(self, url, purpose="page", headers=None, method="GET"):
        response = None
        try:
            for _ in range(7):
                url = checked_url(url, purpose)
                request = self.client.build_request(
                    method, url, headers=headers,
                    timeout=httpx.Timeout(
                        self.settings.media_timeout if purpose == "media" else self.settings.request_timeout,
                        connect=7,
                    ),
                )
                # No automatic cookie jar: a previous user's page must not
                # influence a later anonymous request.
                if not headers or "Cookie" not in headers:
                    request.headers.pop("cookie", None)
                response = await self.client.send(request, stream=True)
                if response.status_code not in (301, 302, 303, 307, 308):
                    yield response
                    return
                location = response.headers.get("location")
                await response.aclose()
                response = None
                if not location:
                    raise ParseError("平台返回了无效的跳转地址。")
                url = urljoin(url, location)
            raise ParseError("分享链接跳转次数过多，请重新复制链接。")
        finally:
            if response is not None:
                await response.aclose()

    async def page(self, url, headers=None):
        async with self.open(url, headers=headers) as response:
            if response.status_code >= 400:
                raise ParseError("平台暂时拒绝访问，请稍后再试或重新复制分享链接。")
            data = bytearray()
            async for chunk in response.aiter_bytes():
                data.extend(chunk)
                if len(data) > MAX_PAGE_BYTES:
                    raise ParseError("平台页面超过大小限制。")
            return data.decode("utf-8", errors="replace"), str(response.url)

    async def aclose(self):
        await self.client.aclose()
