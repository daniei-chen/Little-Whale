from dataclasses import dataclass, field


class ParseError(Exception):
    def __init__(self, message: str, status: int = 422):
        super().__init__(message)
        self.message = message
        self.status = status


@dataclass(frozen=True)
class Asset:
    kind: str
    urls: tuple[str, ...]
    referer: str
    name: str
    codec: str = ""


@dataclass
class Post:
    platform: str
    post_id: str
    title: str
    author: str = ""
    assets: list[Asset] = field(default_factory=list)
    cover: Asset | None = None
    warnings: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class ShareLink:
    platform: str
    url: str
    post_id: str = ""
    kind: str = ""
