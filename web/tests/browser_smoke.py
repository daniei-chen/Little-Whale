"""Real Chromium -> web UI -> API -> controlled upstream -> file download.

Uses synthetic media, not live platforms. Also runs inside the read-only Docker
container in CI; browser temp files and downloads stay in its /tmp tmpfs.
Run from web/: python -m tests.browser_smoke [--screenshots /absolute/path]
"""
import argparse
import asyncio
import hashlib
from pathlib import Path

import uvicorn
from playwright.async_api import async_playwright, expect

from tests.fixture_server import NOTE_ID, VIDEO_ID, app
from tests.synthetic_video import VIDEO


async def check_download(page, locator, signature, expected=None):
    async with page.expect_download() as event:
        await locator.click()
    download = await event.value
    path = await download.path()
    assert path, await download.failure()
    data = Path(path).read_bytes()
    assert data.startswith(signature), download.suggested_filename
    if expected is not None:
        assert hashlib.sha256(data).digest() == hashlib.sha256(expected).digest()
    await download.delete()


async def check(screenshots):
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=8767, access_log=False, log_level="warning"))
    task = asyncio.create_task(server.serve())
    try:
        for _ in range(100):
            if server.started:
                break
            if task.done():
                await task
                raise RuntimeError("Test server exited before starting")
            await asyncio.sleep(.05)
        assert server.started, "Test server failed to start"
        async with async_playwright() as runtime:
            browser = await runtime.chromium.launch(args=["--disable-dev-shm-usage", "--disk-cache-size=0", "--media-cache-size=0"])
            try:
                context = await browser.new_context(viewport={"width": 1440, "height": 1080}, accept_downloads=True, reduced_motion="reduce")
                page = await context.new_page()
                errors = []
                page.on("pageerror", lambda error: errors.append(str(error)))
                await page.goto("http://127.0.0.1:8767/", wait_until="networkidle")
                await expect(page.locator("#headline")).to_contain_text("一个链接，留住好内容")
                await expect(page.locator("#service-status")).to_have_text("服务已就绪")
                await expect(page.locator("#empty-state")).to_be_visible()
                assert await page.locator("#submit").evaluate("e => e.getBoundingClientRect().bottom < innerHeight"), "Primary action below the first screen"
                await page.locator("#help summary").first.click()
                await expect(page.locator("#help details").first).to_have_attribute("open", "")
                await page.locator("#help summary").first.click()
                for width, height in [(320, 740), (390, 844), (768, 900), (1024, 768), (1280, 720), (1440, 1080)]:
                    await page.set_viewport_size({"width": width, "height": height})
                    await page.evaluate("window.scrollTo(0, 0)")
                    assert await page.evaluate("document.documentElement.scrollWidth <= innerWidth"), f"Horizontal overflow at {width}px"
                    assert await page.locator("#submit").evaluate("e => e.getBoundingClientRect().bottom < innerHeight"), f"Primary action below first screen at {width}px"
                if screenshots:
                    await page.screenshot(path=str(screenshots / "desktop.png"), full_page=True)

                # Server errors must be understandable; a failed parse must not
                # render fabricated results or leave the action disabled.
                await page.locator("#share-text").fill("https://example.com/not-supported")
                await page.locator("#submit").click()
                await expect(page.locator("#notice.error")).to_be_visible()
                await expect(page.locator("#results")).to_be_hidden()
                await expect(page.locator("#submit")).to_be_enabled()

                await page.locator("#share-text").fill(f"分享 https://www.xiaohongshu.com/explore/{NOTE_ID}?xsec_token=fixture")
                await expect(page.locator("#detected-label")).to_have_text("已识别 · 小红书")
                await page.locator("#share-text").press("Control+Enter")
                await expect(page.locator("#gallery .image-card")).to_have_count(4)
                await expect(page.locator("#empty-state")).to_be_hidden()
                await page.wait_for_function("() => [...document.querySelectorAll('#gallery img')].every(i => i.complete && i.naturalWidth === 480)")
                await expect(page.locator("#download-selected")).to_have_text("下载选中 4 张")
                await page.locator("#gallery input").first.uncheck()
                assert await page.locator("#select-all").evaluate("e => e.indeterminate")
                await expect(page.locator("#download-selected")).to_have_text("下载选中 3 张")
                await page.locator("#select-all").check()
                await expect(page.locator("#download-selected")).to_have_text("下载选中 4 张")
                if screenshots:
                    await page.screenshot(path=str(screenshots / "gallery.png"), full_page=True)
                await page.locator(".image-open").first.click()
                await expect(page.locator("#image-dialog")).to_be_visible()
                await page.locator("#image-next").click()
                await expect(page.locator("#image-dialog-title")).to_have_text("图片预览 · 2 / 4")
                await page.keyboard.press("ArrowLeft")
                await expect(page.locator("#image-dialog-title")).to_have_text("图片预览 · 1 / 4")
                await check_download(page, page.locator("#download-large"), b"\x89PNG\r\n\x1a\n")
                await page.keyboard.press("Escape")
                await expect(page.locator("#image-dialog")).to_be_hidden()

                await page.set_viewport_size({"width": 390, "height": 844})
                assert await page.evaluate("document.documentElement.scrollWidth <= innerWidth"), "Mobile horizontal overflow"
                await page.locator(".image-open").first.click()
                assert await page.locator("#image-dialog").evaluate("e => e.getBoundingClientRect().right <= innerWidth")
                await page.locator("#close-dialog").click()
                if screenshots:
                    await page.screenshot(path=str(screenshots / "mobile-gallery.png"), full_page=True)
                await page.locator("#clear").click()
                await expect(page.locator("#empty-state")).to_be_visible()
                await page.locator("#clear-input").click()
                await page.evaluate("window.scrollTo(0, 0)")
                assert await page.locator("#submit").evaluate("e => e.getBoundingClientRect().bottom < innerHeight"), "Mobile primary action below the first screen"
                if screenshots:
                    await page.screenshot(path=str(screenshots / "mobile.png"), full_page=True)

                await page.set_viewport_size({"width": 1440, "height": 1080})
                await page.locator("#share-text").fill(f"https://www.douyin.com/video/{VIDEO_ID}")
                await page.locator("#submit").click()
                await expect(page.locator("#video-result")).to_be_visible()
                await page.wait_for_function("() => document.querySelector('#video').readyState >= 2")
                assert await page.locator("#video").evaluate("v => v.videoWidth === 480 && v.duration === 2 && !v.error")
                await check_download(page, page.locator("#download-video"), b"\x00\x00\x00", VIDEO)
                if screenshots:
                    await page.screenshot(path=str(screenshots / "video.png"), full_page=True)

                await page.locator("#share-text").fill("https://www.douyin.com/note/7683036663006886479")
                await page.locator("#submit").click()
                await expect(page.locator("#gallery .image-card")).to_have_count(4)
                await expect(page.locator("#result-platform")).to_contain_text("抖音")
                await page.locator("#select-all").uncheck()
                await expect(page.locator("#download-selected")).to_be_disabled()

                # Pause a real fetch at the browser boundary to exercise cancel.
                release = asyncio.Event()
                async def delay(route):
                    await release.wait()
                    await route.abort()
                await page.route("**/api/parse", delay)
                await page.locator("#submit").click()
                await expect(page.locator("#progress")).to_be_visible()
                await page.locator("#cancel-parse").click()
                await expect(page.locator("#submit")).to_be_enabled()
                await expect(page.locator("#notice")).to_contain_text("已取消")
                release.set()
                await page.unroute_all(behavior="wait")
                await page.locator("#clear-input").click()
                await expect(page.locator("#share-text")).to_have_value("")
                await expect(page.locator("#detected-label")).to_have_text("自动识别平台")
                assert not errors, errors
                print("Browser smoke passed: desktop/mobile, visible primary action, help, empty state, error recovery, XHS/Douyin galleries, selection, viewer navigation, PNG/MP4 downloads, video metadata, cancel, clear; no JS errors.")
                print("Chromium:", browser.version)
                await context.close()
            finally:
                await browser.close()
    finally:
        server.should_exit = True
        await task


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--screenshots", type=Path)
    options = parser.parse_args()
    if options.screenshots:
        options.screenshots.mkdir(parents=True, exist_ok=True)
    asyncio.run(check(options.screenshots))
