"""Production-image checks, run with python -m tests.container_check in Docker."""
import asyncio
import errno
import json
import os
import time
import urllib.request
from pathlib import Path

from app.browser import Browser


async def check():
    assert os.geteuid() == 10001, "Container must use the unprivileged application user"
    mounts = Path("/proc/self/mountinfo").read_text().splitlines()
    assert any(line.split()[4] == "/tmp" and line.split(" - ")[1].startswith("tmpfs ") for line in mounts), "/tmp must be tmpfs"
    probe = Path("/app/app/.write-check")
    try:
        probe.write_text("read-only check")
    except OSError as error:
        assert error.errno == errno.EROFS, "Root filesystem must be read-only"
    else:
        probe.unlink()
        raise AssertionError("Root filesystem is writable")

    for attempt in range(25):
        try:
            with urllib.request.urlopen("http://127.0.0.1:8000/healthz", timeout=3) as response:
                data = json.load(response)
            assert data["status"] == "ok" and data["media_storage"] is False
            break
        except OSError:
            if attempt == 24:
                raise
            time.sleep(1)
    for path, expected in [("/", b'id="parse-form"'), ("/static/app.js", b"parse-form"), ("/static/app.css", b"--blue")]:
        with urllib.request.urlopen("http://127.0.0.1:8000" + path, timeout=5) as response:
            assert response.status == 200 and expected in response.read()
            assert response.headers["Cache-Control"] == "no-store"
            assert "script-src 'self'" in response.headers["Content-Security-Policy"]
    print("Production container passed: non-root, read-only root, tmpfs, health, HTML/JS/CSS, cache and CSP headers")
    browser = Browser()
    try:
        chromium = await browser.ensure()
        print("Production Chromium:", chromium.version)
    finally:
        await browser.aclose()


if __name__ == "__main__":
    asyncio.run(check())
