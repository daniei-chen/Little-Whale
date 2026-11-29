import json
from pathlib import Path

import httpx
import pytest

from app.browser import Browser
from app.config import Settings
from app.models import ParseError
from app.network import Network
from app.parser import Parser

FIXTURES = Path(__file__).resolve().parents[2] / "test" / "fixtures"


async def test_douyin_gallery_flows_through_html_rsc():
    fixture = json.loads((FIXTURES / "note_pace.json").read_text(encoding="utf8"))
    def handler(request):
        if "slidesinfo" in str(request.url):
            return httpx.Response(200, json={"aweme_details": []})
        return httpx.Response(200, text="<script>self.__pace_f.push(" + json.dumps([1, fixture["pace"]]) + ")</script>")
    settings = Settings(browser_enabled=False)
    network = Network(settings, httpx.MockTransport(handler))
    post = await Parser(network, Browser(False), settings).parse(fixture["url"])
    assert len(post.assets) == 46 and post.assets[0].kind == "image"
    await network.aclose()


async def test_xhs_short_link_preserves_token_and_share_parameters():
    note_id = "65a1b2c3d4e5f6a7b8c9d0e1"
    visited = []
    def handler(request):
        visited.append(str(request.url))
        if request.url.host == "xhslink.com":
            return httpx.Response(302, headers={"Location": f"https://www.xiaohongshu.com/explore/{note_id}?xsec_token=abc%3D&share_id=keep"})
        return httpx.Response(200, text="<script>window.__INITIAL_STATE__=" + json.dumps({"noteData": {"data": {"noteData": {"noteId": note_id, "type": "video", "video": {"originVideoKey": "test.mp4"}}}}}) + "</script>")
    settings = Settings(browser_enabled=False)
    network = Network(settings, httpx.MockTransport(handler))
    post = await Parser(network, Browser(False), settings).parse("文案 https://xhslink.com/a/test")
    assert post.assets[0].kind == "video"
    assert "xsec_token=abc%3D&share_id=keep" in visited[-1]
    await network.aclose()


async def test_public_pages_have_no_cross_request_cookie_leak():
    cookies = []
    def handler(request):
        cookies.append(request.headers.get("Cookie"))
        return httpx.Response(200, text="empty", headers={"Set-Cookie": "web_session=private; Path=/; Secure"})
    network = Network(Settings(), httpx.MockTransport(handler))
    await network.page("https://www.xiaohongshu.com/")
    await network.page("https://www.xiaohongshu.com/")
    assert cookies == [None, None]
    await network.aclose()


async def test_platform_block_is_a_useful_failure_not_empty_success():
    settings = Settings(browser_enabled=False)
    network = Network(settings, httpx.MockTransport(lambda r: httpx.Response(200, text="<html>login</html>")))
    with pytest.raises(ParseError, match="平台验证"):
        await Parser(network, Browser(False), settings).parse("https://www.douyin.com/video/7682785097179364069")
    await network.aclose()
