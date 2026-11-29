import asyncio
import json
import logging
import time
from urllib.parse import parse_qs, urljoin, urlsplit

import httpx

from .config import DESKTOP_UA, MOBILE_UA
from .extractors import douyin_post, page_payloads, xhs_post
from .models import ParseError
from .security import checked_url, extract_share, identify

log = logging.getLogger("whale")


class Parser:
    def __init__(self, network, browser, settings):
        self.network, self.browser, self.settings = network, browser, settings

    async def parse(self, text):
        link = extract_share(text)
        async with asyncio.timeout(self.settings.parse_timeout):
            return await self._parse(link)

    async def _parse(self, link):
        # Reserve time for the browser rather than exhausting the total
        # request budget on sequential HTTP fallbacks.
        http_deadline = time.monotonic() + 25

        async def page(url, headers=None):
            remaining = http_deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError
            async with asyncio.timeout(min(7, remaining)):
                return await self.network.page(url, headers)

        first_html = None
        if not link.post_id:
            first_html, final_url = await page(link.url)
            # Short links can redirect through a login page that contains the
            # genuine signed share URL; retain every original query parameter.
            query = parse_qs(urlsplit(final_url).query)
            redirect = query.get("redirectPath", [""])[0]
            if redirect:
                final_url = checked_url(urljoin(final_url, redirect))
            resolved = identify(final_url)
            if resolved.platform != link.platform or not resolved.post_id:
                raise ParseError("短链接未返回具体作品，请从 App 重新复制完整分享链接。")
            link = resolved
        extractor = douyin_post if link.platform == "douyin" else xhs_post
        if first_html:
            for payload in page_payloads(first_html):
                post = extractor(payload, link.post_id)
                if post:
                    return post
        if link.platform == "douyin":
            for suffix in ("", "&request_source=200"):
                target = f"https://www.iesdouyin.com/web/api/v2/aweme/slidesinfo/?aweme_ids=%5B{link.post_id}%5D{suffix}"
                try:
                    body, _ = await page(target)
                    post = extractor(json.loads(body), link.post_id)
                    if post:
                        return post
                except (ParseError, httpx.HTTPError, ValueError, OSError, TimeoutError):
                    continue
            targets = list(dict.fromkeys([
                link.url,
                f"https://www.douyin.com/{'note' if link.kind == 'images' else 'video'}/{link.post_id}",
                f"https://www.iesdouyin.com/share/{'slides' if link.kind == 'images' else 'video'}/{link.post_id}/",
            ]))
        else:
            targets = [link.url]
        for target in targets:
            try:
                body, _ = await page(target, headers={
                    "User-Agent": MOBILE_UA if link.platform == "xhs" or link.kind != "images" else DESKTOP_UA,
                    "Accept": "text/html,application/xhtml+xml,application/json",
                    "Accept-Language": "zh-CN,zh;q=0.9",
                })
                for payload in page_payloads(body):
                    post = extractor(payload, link.post_id)
                    if post:
                        return post
            except (ParseError, httpx.HTTPError, ValueError, OSError, TimeoutError):
                continue
        try:
            browser_targets = [(u, link.platform == "xhs" or link.kind != "images") for u in targets]
            post = await self.browser.parse(link, link.post_id, browser_targets)
            if post:
                return post
        except (ImportError, OSError):
            log.warning("Browser fallback unavailable; install Chromium as documented")
        except Exception as exc:
            # Log the exception class only: platform exceptions often contain
            # signed share URLs, cookies or entire response bodies.
            log.warning("Browser fallback failed (%s)", type(exc).__name__)
        name = "抖音" if link.platform == "douyin" else "小红书"
        raise ParseError(
            f"{name}没有返回可用的作品数据。请重新复制完整分享链接；若作品在 App 中可见，可能是平台验证、服务器 IP 限制或链接已过期。"
        )
