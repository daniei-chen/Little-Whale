import json
from pathlib import Path

from app.browser import Browser
from app.security import identify


async def test_fallback_recovers_from_navigation_and_closes_context():
    fixture = json.loads((Path(__file__).parents[2] / "test/fixtures/video_mobile_router.json").read_text(encoding="utf8"))
    class Page:
        calls = 0
        def on(self, *args):
            pass
        async def goto(self, *args, **kwargs):
            pass
        async def evaluate(self, *args):
            self.calls += 1
            if self.calls == 1:
                raise RuntimeError("Execution context destroyed by navigation")
            return [fixture]
        def is_closed(self):
            return False
    class Context:
        closed = False
        async def add_init_script(self, *args):
            pass
        async def route(self, *args):
            pass
        async def new_page(self):
            return Page()
        async def close(self):
            self.closed = True
    context = Context()
    class BrowserHandle:
        async def new_context(self, **kwargs):
            assert kwargs["accept_downloads"] is False
            assert kwargs["service_workers"] == "block"
            return context
    browser = Browser()
    async def ensure():
        return BrowserHandle()
    browser.ensure = ensure
    link = identify("https://www.douyin.com/video/7682785097179364069")
    post = await browser.parse(link, link.post_id, [(link.url, True)])
    assert post.assets[0].kind == "video" and context.closed
