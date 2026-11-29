import asyncio
import base64
import json

import httpx
import pytest

from app.browser import Browser
from app.config import Settings
from app.main import create_app
from app.media import MediaStore, relay
from app.models import Asset, ParseError, Post
from app.network import Network

PNG = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+jK1kAAAAASUVORK5CYII=")
MP4 = b"\x00\x00\x00\x18ftypisom\x00\x00\x00\x00isommp42" + b"x" * 150000
NOTE_ID = "65a1b2c3d4e5f6a7b8c9d0e1"


class Bytes(httpx.AsyncByteStream):
    def __init__(self, content):
        self.content = content
        self.closed = False
        self.reads = 0
    async def __aiter__(self):
        for i in range(0, len(self.content), 4096):
            self.reads += 1
            yield self.content[i:i + 4096]
    async def aclose(self):
        self.closed = True


def fixture_handler(request):
    url = str(request.url)
    if "xiaohongshu.com/explore/" in url:
        note = {"noteId": NOTE_ID, "title": "<script>unsafe</script>", "type": "normal", "imageList": [{"url": "https://sns-img-bd.xhscdn.com/test.png"}]}
        html = "<script>window.__INITIAL_STATE__=" + json.dumps({"noteData": {"data": {"noteData": note}}}) + "</script>"
        return httpx.Response(200, text=html)
    if "slidesinfo" in url:
        return httpx.Response(200, json={"aweme_details": [{"aweme_id": "7682785097179364069", "desc": "抖音视频", "video": {"play_addr": {"url_list": ["https://v3.douyinvod.com/test.mp4"]}}}]})
    if "test.png" in url:
        return httpx.Response(200, headers={"Content-Type": "image/png", "Content-Length": str(len(PNG))}, stream=Bytes(PNG))
    if "test.mp4" in url:
        if request.headers.get("range") == "bytes=100-199":
            return httpx.Response(206, headers={"Content-Type": "video/mp4", "Content-Range": f"bytes 100-199/{len(MP4)}", "Content-Length": "100", "Accept-Ranges": "bytes"}, stream=Bytes(MP4[100:200]))
        return httpx.Response(200, headers={"Content-Type": "video/mp4", "Content-Length": str(len(MP4))}, stream=Bytes(MP4))
    return httpx.Response(403)


@pytest.fixture
async def client():
    settings = Settings(browser_enabled=False)
    network = Network(settings, httpx.MockTransport(fixture_handler))
    app = create_app(settings, network=network)
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as c:
            yield c


async def test_page_assets_and_no_cache_headers(client):
    for path in ("/", "/static/app.js", "/static/app.css", "/healthz"):
        response = await client.get(path)
        assert response.status_code == 200
        assert response.headers["Cache-Control"] == "no-store"
    assert (await client.get("/healthz")).json()["media_storage"] is False


async def test_xhs_parse_preview_and_download_end_to_end(client):
    response = await client.post("/api/parse", json={"text": f"分享 https://www.xiaohongshu.com/explore/{NOTE_ID}?xsec_token=keepme"})
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["assets"][0]["kind"] == "image"
    assert "xhscdn.com" not in response.text  # no arbitrary URL forwarding endpoint
    preview = await client.get(data["assets"][0]["preview_url"])
    assert preview.content == PNG
    assert preview.headers["Cache-Control"] == "no-store, private"
    assert preview.headers["X-Accel-Buffering"] == "no"
    download = await client.get(data["assets"][0]["download_url"])
    assert download.content == PNG
    assert download.headers["Content-Disposition"].startswith("attachment;")
    assert ".png" in download.headers["Content-Disposition"]


async def test_douyin_video_range_and_head(client):
    data = (await client.post("/api/parse", json={"text": "https://www.douyin.com/video/7682785097179364069"})).json()
    url = data["assets"][0]["preview_url"]
    response = await client.get(url, headers={"Range": "bytes=100-199"})
    assert response.status_code == 206
    assert response.content == MP4[100:200]
    assert response.headers["Content-Range"] == f"bytes 100-199/{len(MP4)}"
    head = await client.head(url)
    assert head.status_code == 200 and not head.content
    assert head.headers["Content-Length"] == str(len(MP4))
    assert (await client.get(url, headers={"Range": "bytes=0-1,5-6"})).status_code == 416


async def test_bad_input_and_expired_token(client):
    assert (await client.post("/api/parse", json={"text": "http://127.0.0.1/"})).status_code == 422
    assert (await client.post("/api/parse", content=b"x" * 17000)).status_code == 413
    assert (await client.post("/api/parse", json={})).status_code == 422
    assert (await client.get("/api/media/not-a-token")).status_code == 410


def test_registry_expires_and_bounds_metadata():
    now = [0]
    store = MediaStore(ttl=10, capacity=2, clock=lambda: now[0])
    asset = Asset("image", ("https://sns-img-bd.xhscdn.com/a.jpg",), "", "a")
    first = store.add(asset).split("/")[-1]
    store.add(asset); store.add(asset)
    with pytest.raises(ParseError):
        store.get(first)
    now[0] = 11
    store.prune()
    assert not store.entries


async def test_basic_auth_protects_page_api_and_assets():
    settings = Settings(access_password="test-pass", browser_enabled=False)
    app = create_app(settings)
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url="http://test") as client:
            for path in ("/", "/static/app.js", "/api/media/anything"):
                assert (await client.get(path)).status_code == 401
            assert (await client.post("/api/parse", json={})).status_code == 401
            assert (await client.get("/healthz")).status_code == 200
            assert (await client.get("/", auth=("whale", "test-pass"))).status_code == 200


async def test_relay_only_reads_initial_chunk_then_closes_on_cancel():
    stream = Bytes(MP4)
    network = Network(Settings(), httpx.MockTransport(lambda r: httpx.Response(200, headers={"Content-Type": "video/mp4"}, stream=stream)))
    class Request:
        headers = {}
        method = "GET"
        async def is_disconnected(self):
            return False
    slots = asyncio.Semaphore(1)
    asset = Asset("video", ("https://v3.douyinvod.com/test.mp4",), "https://www.douyin.com/", "视频")
    response = await relay(Request(), asset, network, slots)
    assert stream.reads < 37  # first 64 KiB, not the whole 150 KiB body
    iterator = response.body_iterator
    assert len(await anext(iterator)) == 65536
    await iterator.aclose()
    assert stream.closed and slots._value == 1
    await network.aclose()


async def test_html_disguised_as_video_is_rejected():
    network = Network(Settings(), httpx.MockTransport(lambda r: httpx.Response(200, headers={"Content-Type": "video/mp4"}, stream=Bytes(b"<html>login required</html>"))))
    class Request:
        headers = {}
        method = "GET"
    with pytest.raises(ParseError, match="媒体地址"):
        await relay(Request(), Asset("video", ("https://v3.douyinvod.com/fake.mp4",), "", "视频"), network, asyncio.Semaphore(1))
    await network.aclose()


async def test_cdn_choice_is_pinned_for_later_range_requests():
    visited = []
    first_now_works = [False]
    def handler(request):
        visited.append(request.url.path)
        if request.url.path == "/first.mp4" and not first_now_works[0]:
            return httpx.Response(403)
        return httpx.Response(200, headers={"Content-Type": "video/mp4"}, stream=Bytes(MP4))
    settings = Settings(browser_enabled=False)
    app = create_app(settings, network=Network(settings, httpx.MockTransport(handler)))
    url = app.state.media_store.add(Asset("video", ("https://v3.douyinvod.com/first.mp4", "https://v3.douyinvod.com/second.mp4"), "", "作品"))
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url="http://test") as client:
            assert (await client.get(url)).status_code == 200
            first_now_works[0] = True
            assert (await client.get(url, headers={"Range": "bytes=0-"})).status_code == 200
    assert visited == ["/first.mp4", "/second.mp4", "/second.mp4"]
