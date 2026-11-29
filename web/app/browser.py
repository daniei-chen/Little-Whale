"""Optional in-memory browser fallback. Docker puts all Chromium temp IO in tmpfs."""
import asyncio
import time
from urllib.parse import urlsplit

from .config import DESKTOP_UA, MOBILE_UA
from .extractors import douyin_post, xhs_post
from .network import public_addresses
from .security import checked_url

SNAPSHOT = """() => {
  const out = [];
  for (const key of ['_ROUTER_DATA','__INITIAL_STATE__','__pace_f','RENDER_DATA']) {
    try { const data = JSON.stringify(window[key]); if(data && data.length < 4000000) out.push(JSON.parse(data)); } catch {}
  }
  for (const data of window.__whaleResponses || []) out.push(data);
  return out;
}"""
HOOK = """(() => {
  window.__whaleResponses = [];
  const take = (url, value) => {
    if (!/aweme.*(?:detail|slidesinfo)/.test(url) || window.__whaleResponses.length >= 6) return;
    if (typeof value === 'string' && value.length < 4000000) {
      try { window.__whaleResponses.push(JSON.parse(value)); } catch {}
    }
  };
  const originalFetch = window.fetch;
  window.fetch = async function(...args) {
    const response = await originalFetch.apply(this, args);
    if (/aweme.*(?:detail|slidesinfo)/.test(response.url)) response.clone().text().then(t => take(response.url,t)).catch(()=>{});
    return response;
  };
  const open = XMLHttpRequest.prototype.open;
  XMLHttpRequest.prototype.open = function(method,url,...rest) {
    this.addEventListener('load',()=>{try{take(String(url),this.responseText)}catch{}});
    return open.call(this,method,url,...rest);
  };
})();"""


class Browser:
    def __init__(self, enabled=True):
        self.enabled = enabled
        self.runtime = None
        self.browser = None
        self.lock = asyncio.Lock()
        self.slots = asyncio.Semaphore(1)

    async def ensure(self):
        async with self.lock:
            if self.browser and self.browser.is_connected():
                return self.browser
            from playwright.async_api import async_playwright
            if self.runtime is None:
                self.runtime = await async_playwright().start()
            self.browser = await self.runtime.chromium.launch(
                headless=True,
                args=["--disable-dev-shm-usage", "--disk-cache-size=0", "--media-cache-size=0"],
            )
            return self.browser

    async def parse(self, link, post_id, targets):
        if not self.enabled:
            return None
        async with self.slots:
            browser = await self.ensure()
            extractor = douyin_post if link.platform == "douyin" else xhs_post
            deadline = time.monotonic() + 30
            for target, mobile in targets[:2]:
                if time.monotonic() >= deadline:
                    break
                context = await browser.new_context(
                    user_agent=MOBILE_UA if mobile else DESKTOP_UA,
                    viewport={"width": 390, "height": 844} if mobile else {"width": 1440, "height": 900},
                    is_mobile=mobile, has_touch=mobile,
                    accept_downloads=False, service_workers="block",
                )
                try:
                    await context.add_init_script(HOOK)
                    dns_checked = set()

                    async def guard(route):
                        try:
                            request = route.request
                            if request.resource_type in {"image", "media", "font"}:
                                return await route.abort()
                            value = checked_url(request.url, "browser")
                            host = urlsplit(value).hostname
                            if host not in dns_checked:
                                await public_addresses(host, 443)
                                dns_checked.add(host)
                            return await route.continue_()
                        except Exception:
                            await route.abort()

                    await context.route("**/*", guard)
                    page = await context.new_page()
                    page.on("download", lambda download: asyncio.create_task(download.cancel()))
                    try:
                        await page.goto(checked_url(target), wait_until="domcontentloaded", timeout=max(1, min(12000, int((deadline - time.monotonic()) * 1000))))
                    except Exception:
                        pass
                    local_deadline = min(deadline, time.monotonic() + 13)
                    while time.monotonic() < local_deadline:
                        try:
                            payloads = await page.evaluate(SNAPSHOT)
                        except Exception:
                            # Mobile share pages commonly navigate again after
                            # DOMContentLoaded; wait for their new JS context.
                            if page.is_closed():
                                break
                            await asyncio.sleep(.4)
                            continue
                        for payload in payloads:
                            post = extractor(payload, post_id)
                            if post:
                                return post
                        await asyncio.sleep(.6)
                finally:
                    await context.close()
        return None

    async def aclose(self):
        if self.browser:
            await self.browser.close()
        if self.runtime:
            await self.runtime.stop()
