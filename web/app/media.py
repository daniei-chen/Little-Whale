import asyncio
import re
import secrets
import time
from collections import OrderedDict
from dataclasses import dataclass, field
from urllib.parse import quote

import httpx
import anyio
from fastapi.responses import Response, StreamingResponse
from starlette.background import BackgroundTask

from .config import MOBILE_UA
from .models import Asset, ParseError


@dataclass
class Entry:
    asset: Asset
    expires: float
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)


class MediaStore:
    """Only metadata, never bytes. Tokens disappear on TTL expiry or restart."""
    def __init__(self, ttl=900, capacity=2048, clock=time.monotonic):
        self.ttl, self.capacity, self.clock = ttl, capacity, clock
        self.entries = OrderedDict()

    def prune(self):
        now = self.clock()
        for key in list(self.entries):
            if self.entries[key].expires <= now:
                del self.entries[key]

    def add(self, asset):
        self.prune()
        while len(self.entries) >= self.capacity:
            self.entries.popitem(last=False)
        token = secrets.token_urlsafe(24)
        self.entries[token] = Entry(asset, self.clock() + self.ttl)
        return "/api/media/" + token

    def get(self, token):
        return self.resolve(token).asset

    def resolve(self, token):
        self.prune()
        if token not in self.entries:
            raise ParseError("预览或下载地址已过期，请重新解析作品。", 410)
        return self.entries[token]


def sniff(data):
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg", ".jpg"
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png", ".png"
    if data.startswith((b"GIF87a", b"GIF89a")):
        return "image/gif", ".gif"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp", ".webp"
    if data[4:8] == b"ftyp":
        brand = data[8:12]
        if brand in (b"avif", b"avis"):
            return "image/avif", ".avif"
        if brand in (b"heic", b"heix", b"hevc", b"mif1"):
            return "image/heic", ".heic"
        return ("video/quicktime", ".mov") if brand == b"qt  " else ("video/mp4", ".mp4")
    if data.startswith(b"\x1aE\xdf\xa3"):
        return "video/webm", ".webm"
    return None


def filename(name, extension):
    safe = re.sub(r'[\x00-\x1f\x7f<>:"/\\|?*]', "_", name).strip(" .")[:90] or "小鲸鱼"
    return safe + extension


async def relay(request, asset, network, semaphore, download=False, on_selected=None):
    range_header = request.headers.get("range")
    if range_header and not re.fullmatch(r"bytes=(?:\d+-\d*|-\d+)", range_header):
        raise ParseError("不支持此分段请求。", 416)
    try:
        await asyncio.wait_for(semaphore.acquire(), timeout=2)
    except TimeoutError:
        raise ParseError("当前下载连接较多，请稍后再试。", 429) from None
    context = None
    released = False

    async def cleanup():
        nonlocal context, released
        if released:
            return
        released = True
        try:
            if context is not None:
                # Starlette cancels its response task on disconnect. Ensure
                # that cancellation cannot interrupt closing the upstream.
                with anyio.CancelScope(shield=True):
                    await context.__aexit__(None, None, None)
        finally:
            semaphore.release()

    try:
        headers = {"Referer": asset.referer, "User-Agent": MOBILE_UA, "Accept-Encoding": "identity"}
        if range_header:
            headers["Range"] = range_header
        selected = None
        for candidate in asset.urls[:8]:
            cm = network.open(candidate, "media", headers, method="GET")
            try:
                upstream = await cm.__aenter__()
                if upstream.status_code == 416:
                    response_headers = {"Cache-Control": "no-store"}
                    if upstream.headers.get("content-range"):
                        response_headers["Content-Range"] = upstream.headers["content-range"]
                    await cm.__aexit__(None, None, None)
                    await cleanup()
                    return Response(status_code=416, headers=response_headers)
                if upstream.status_code not in (200, 206) or upstream.headers.get("content-encoding", "identity") not in ("identity", ""):
                    await cm.__aexit__(None, None, None)
                    continue
                iterator = upstream.aiter_raw(chunk_size=64 * 1024)
                first = await anext(iterator, b"")
                if not first:
                    await cm.__aexit__(None, None, None)
                    continue
                content_type = upstream.headers.get("content-type", "").split(";", 1)[0].lower()
                detected = sniff(first)
                content_range = upstream.headers.get("content-range", "")
                partial = re.fullmatch(r"bytes (\d+)-(\d+)/(?:\d+|\*)", content_range)
                nonzero = upstream.status_code == 206 and partial and int(partial[1]) > 0
                if upstream.status_code == 206 and not partial:
                    await cm.__aexit__(None, None, None)
                    continue
                if not nonzero:
                    if not detected or not detected[0].startswith(asset.kind + "/"):
                        await cm.__aexit__(None, None, None)
                        continue
                    content_type, extension = detected
                else:
                    if not content_type.startswith(asset.kind + "/"):
                        await cm.__aexit__(None, None, None)
                        continue
                    extension = {"image/jpeg": ".jpg", "image/png": ".png", "image/webp": ".webp", "video/quicktime": ".mov", "video/webm": ".webm"}.get(content_type, ".mp4" if asset.kind == "video" else ".jpg")
                context = cm
                selected = upstream, iterator, first, content_type, extension
                if on_selected is not None:
                    on_selected(candidate)
                break
            except (httpx.HTTPError, OSError, ParseError, StopAsyncIteration):
                await cm.__aexit__(None, None, None)
                continue
        if selected is None:
            raise ParseError("媒体地址已失效或被平台限制，请重新解析后重试。", 502)
        upstream, iterator, first, content_type, extension = selected
        disposition = "attachment" if download else "inline"
        response_headers = {
            "Content-Type": content_type,
            "Content-Disposition": f"{disposition}; filename=\"little-whale{extension}\"; filename*=UTF-8''{quote(filename(asset.name, extension), safe='')}",
            "Cache-Control": "no-store, private",
            "X-Accel-Buffering": "no",
            "X-Content-Type-Options": "nosniff",
        }
        for key in ("Content-Length", "Content-Range", "Accept-Ranges"):
            if key.lower() in upstream.headers:
                response_headers[key] = upstream.headers[key]
        if request.method == "HEAD":
            await cleanup()
            return Response(status_code=upstream.status_code, headers=response_headers)

        async def chunks():
            try:
                yield first
                async for chunk in iterator:
                    if await request.is_disconnected():
                        break
                    yield chunk
            finally:
                await cleanup()

        return StreamingResponse(
            chunks(), status_code=upstream.status_code, headers=response_headers,
            background=BackgroundTask(cleanup),
        )
    except BaseException:
        await cleanup()
        raise
