import asyncio
import base64
import hmac
import json
import logging
import time
from collections import OrderedDict
from contextlib import asynccontextmanager
from dataclasses import replace
from pathlib import Path

import httpx
from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from .browser import Browser
from .config import Settings
from .media import MediaStore, relay
from .models import ParseError
from .network import Network
from .parser import Parser

STATIC = Path(__file__).parent / "static"
log = logging.getLogger("whale")


class RateLimit:
    def __init__(self):
        self.clients = OrderedDict()

    def allow(self, key):
        now = time.monotonic()
        hits = [t for t in self.clients.pop(key, []) if now - t < 60]
        allowed = len(hits) < 12
        if allowed:
            hits.append(now)
        self.clients[key] = hits
        while len(self.clients) > 2048:
            self.clients.popitem(last=False)
        return allowed


def create_app(settings=None, network=None, browser=None, parser=None):
    settings = settings or Settings.from_env()
    network = network if network is not None else Network(settings)
    browser = browser if browser is not None else Browser(settings.browser_enabled)
    parser = parser if parser is not None else Parser(network, browser, settings)
    store = MediaStore(settings.media_ttl, settings.max_assets)
    parse_slots = asyncio.Semaphore(settings.parse_concurrency)
    stream_slots = asyncio.Semaphore(settings.stream_concurrency)
    limiter = RateLimit()

    async def expiry_sweep():
        while True:
            await asyncio.sleep(30)
            store.prune()

    @asynccontextmanager
    async def lifespan(app):
        sweeper = asyncio.create_task(expiry_sweep())
        try:
            yield
        finally:
            sweeper.cancel()
            try:
                await sweeper
            except asyncio.CancelledError:
                pass
            store.entries.clear()
            await browser.aclose()
            await network.aclose()

    app = FastAPI(title="小鲸鱼网页版", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    app.state.media_store = store

    @app.middleware("http")
    async def protections(request, call_next):
        if settings.access_password and request.url.path != "/healthz":
            authenticated = False
            try:
                scheme, value = request.headers.get("authorization", "").split(" ", 1)
                username, _, password = base64.b64decode(value, validate=True).partition(b":")
                authenticated = scheme.lower() == "basic" and hmac.compare_digest(username, b"whale") and hmac.compare_digest(password, settings.access_password.encode())
            except (ValueError, UnicodeError):
                pass
            if not authenticated:
                return JSONResponse({"error": "需要访问密码。"}, status_code=401, headers={"WWW-Authenticate": 'Basic realm="Little Whale", charset="UTF-8"', "Cache-Control": "no-store"})
        response = await call_next(request)
        response.headers.setdefault("Cache-Control", "no-store")
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Content-Security-Policy"] = "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self'; media-src 'self'; connect-src 'self'; font-src 'self'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'"
        return response

    @app.exception_handler(ParseError)
    async def parse_error(request, exc):
        headers = {"Cache-Control": "no-store"}
        if exc.status == 429:
            headers["Retry-After"] = "10"
        return JSONResponse({"error": exc.message}, status_code=exc.status, headers=headers)

    @app.exception_handler(Exception)
    async def unexpected(request, exc):
        log.error("Request failed (%s)", type(exc).__name__)
        return JSONResponse({"error": "服务暂时不可用，请稍后再试。"}, status_code=500, headers={"Cache-Control": "no-store"})

    @app.get("/healthz")
    async def health():
        return {"status": "ok", "platforms": ["douyin", "xhs"], "media_storage": False}

    @app.get("/")
    async def index():
        return FileResponse(STATIC / "index.html")

    @app.post("/api/parse")
    async def parse(request: Request):
        body = bytearray()
        async for chunk in request.stream():
            body.extend(chunk)
            if len(body) > 16384:
                raise ParseError("分享文案过长，请只粘贴一条作品链接。", 413)
        try:
            data = json.loads(body)
            value = data.get("text") if isinstance(data, dict) else None
        except ValueError:
            value = None
        if not isinstance(value, str) or not value.strip() or len(value) > 8192:
            raise ParseError("请粘贴一条分享链接或完整分享文案。")
        if not limiter.allow(request.client.host if request.client else "unknown"):
            raise ParseError("解析过于频繁，请稍等一分钟。", 429)
        try:
            await asyncio.wait_for(parse_slots.acquire(), timeout=2)
        except TimeoutError:
            raise ParseError("当前解析任务较多，请稍后再试。", 429) from None
        try:
            post = await parser.parse(value)
        except TimeoutError:
            raise ParseError("解析超时，请稍后重试；也可重新复制分享链接。", 504) from None
        except (httpx.HTTPError, OSError):
            raise ParseError("无法连接平台，请检查服务器网络后重试。", 502) from None
        finally:
            parse_slots.release()
        if not post.assets or len(post.assets) > 200:
            raise ParseError("作品媒体数量不在支持范围内。")
        assets = []
        for i, asset in enumerate(post.assets):
            url = store.add(asset)
            assets.append({"id": i + 1, "kind": asset.kind, "preview_url": url, "download_url": url + "?download=1", "codec": asset.codec})
        cover_url = store.add(post.cover) if post.cover else ""
        return {
            "platform": post.platform, "post_id": post.post_id, "title": post.title,
            "author": post.author, "assets": assets, "cover_url": cover_url,
            "warnings": post.warnings, "expires_in": settings.media_ttl,
        }

    @app.api_route("/api/media/{token}", methods=["GET", "HEAD"])
    async def media(request: Request, token: str, download: bool = False):
        entry = store.resolve(token)
        # Select one resource per capability. A later seek/download must not
        # silently switch to a different CDN encoding with different byte offsets.
        async with entry.lock:
            def pin(url):
                entry.asset = replace(entry.asset, urls=(url,))
            return await relay(request, entry.asset, network, stream_slots, download, on_selected=pin)

    app.mount("/static", StaticFiles(directory=STATIC), name="static")
    return app


app = create_app()
