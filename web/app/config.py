import os
from dataclasses import dataclass


@dataclass(frozen=True)
class Settings:
    browser_enabled: bool = True
    parse_timeout: float = 65
    request_timeout: float = 12
    media_timeout: float = 30
    media_ttl: int = 900
    max_assets: int = 2048
    parse_concurrency: int = 2
    stream_concurrency: int = 8
    access_password: str = ""

    @classmethod
    def from_env(cls):
        return cls(
            browser_enabled=os.getenv("BROWSER_ENABLED", "true").lower() == "true",
            access_password=os.getenv("ACCESS_PASSWORD", ""),
        )


MOBILE_UA = (
    "Mozilla/5.0 (iPhone; CPU iPhone OS 17_5 like Mac OS X) "
    "AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.5 Mobile/15E148 Safari/604.1"
)
DESKTOP_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
