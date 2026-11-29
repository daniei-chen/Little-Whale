"""LOCAL TESTS ONLY: controlled upstream for exercising the real parser and UI.

Not copied into Docker. Never imported by app.main and never used on failures.
"""
import json
import struct
import zlib
from pathlib import Path

import httpx

from app.config import Settings
from app.main import create_app
from app.network import Network
from tests.synthetic_video import VIDEO

VIDEO_ID = "7682785097179364069"
NOTE_ID = "65a1b2c3d4e5f6a7b8c9d0e1"
ROOT = Path(__file__).resolve().parents[1]


class Bytes(httpx.AsyncByteStream):
    """Small chunks from an artificial test resource, never a real user file."""
    def __init__(self, content):
        self.content = content

    async def __aiter__(self):
        for offset in range(0, len(self.content), 4096):
            yield self.content[offset:offset + 4096]


def png(color):
    width, height = 480, 640
    def chunk(name, data):
        return struct.pack(">I", len(data)) + name + data + struct.pack(">I", zlib.crc32(name + data))
    rows = b"".join(b"\0" + bytes(color) * width for _ in range(height))
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)) + chunk(b"IDAT", zlib.compress(rows)) + chunk(b"IEND", b"")


def handler(request):
    url = str(request.url)
    if "slidesinfo" in url:
        gallery = "7683036663006886479" in url
        if gallery:
            fixture = json.loads((ROOT.parent / "test/fixtures/note_pace.json").read_text(encoding="utf8"))
            from app.extractors import fragments, objects
            source = next(item for frame in fragments(fixture["pace"]) for item in objects(frame) if item.get("awemeId") == "7683036663006886479")
            source = dict(source, images=[{"urlList": [f"https://p3.douyinpic.com/test-{i}.png"]} for i in range(4)])
        else:
            source = {"aweme_id": VIDEO_ID, "desc": "小鲸鱼 · 视频链路测试", "author": {"nickname": "本地测试样本"}, "video": {"play_addr": {"url_list": ["https://v3.douyinvod.com/test.mp4"]}}}
        return httpx.Response(200, json={"aweme_details": [source]})
    if "xiaohongshu.com/explore/" in url:
        note = {"noteId": NOTE_ID, "title": "小鲸鱼 · 图集链路测试", "user": {"nickname": "本地测试样本"}, "type": "normal", "imageList": [{"url": f"https://sns-img-bd.xhscdn.com/test-{i}.png"} for i in range(4)]}
        return httpx.Response(200, text="<script>window.__INITIAL_STATE__=" + json.dumps({"noteData": {"data": {"noteData": note}}}) + "</script>")
    if url.endswith(".png"):
        index = int(url.rsplit("-", 1)[-1].split(".")[0])
        data = png([(77,107,254),(113,157,149),(229,181,125),(151,137,189)][index % 4])
        return httpx.Response(200, headers={"Content-Type": "image/png", "Content-Length": str(len(data))}, stream=Bytes(data))
    if url.endswith(".mp4"):
        data = VIDEO
        headers = {"Content-Type": "video/mp4", "Accept-Ranges": "bytes"}
        status = 200
        if "range" in request.headers:
            start, _, end = request.headers["range"].removeprefix("bytes=").partition("-")
            lo, hi = int(start or 0), int(end) if end else len(data) - 1
            headers["Content-Range"] = f"bytes {lo}-{hi}/{len(data)}"
            data, status = data[lo:hi + 1], 206
        headers["Content-Length"] = str(len(data))
        return httpx.Response(status, headers=headers, stream=Bytes(data))
    return httpx.Response(404)


settings = Settings(browser_enabled=False)
app = create_app(settings, network=Network(settings, httpx.MockTransport(handler)))
