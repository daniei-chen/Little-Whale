"""URL boundaries apply before requests AND after every redirect.

The transport additionally resolves and pins public addresses at connect time.
Media URLs are never accepted from an HTTP query parameter: callers receive
unguessable, expiring capabilities for assets produced by the parser.
"""
import ipaddress
import re
from urllib.parse import parse_qs, urlsplit, urlunsplit

from .models import ParseError, ShareLink

PAGE_HOSTS = ("douyin.com", "iesdouyin.com", "xiaohongshu.com", "xhslink.com", "xhslink.cn")
MEDIA_HOSTS = (
    "douyin.com", "iesdouyin.com", "douyinvod.com", "douyinpic.com",
    "douyinstatic.com", "byteimg.com", "ibytedtos.com", "bytecdn.cn",
    "bytecdn.com", "snssdk.com", "pstatp.com", "amemv.com", "zjcdn.com",
    "toutiaovod.com", "volccdn.com", "bytefcdnrd.com", "xhscdn.com", "xiaohongshu.com",
)
BROWSER_HOSTS = PAGE_HOSTS + MEDIA_HOSTS + (
    "bytedance.com", "bytednsdoc.com", "bytegecko.com", "bytegoofy.com",
    "bytetos.com", "bytetcc.com", "douyinliving.com", "xhsstatic.com",
)


def host_matches(host: str, suffixes: tuple[str, ...]) -> bool:
    host = host.lower().rstrip(".")
    return any(host == root or host.endswith("." + root) for root in suffixes)


def is_public_address(value: str) -> bool:
    try:
        address = ipaddress.ip_address(value)
        if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped:
            address = address.ipv4_mapped
        if isinstance(address, ipaddress.IPv6Address):
            if address.sixtofour and not is_public_address(str(address.sixtofour)):
                return False
            if address in ipaddress.ip_network("64:ff9b::/96"):
                return is_public_address(str(ipaddress.IPv4Address(int(address) & 0xffffffff)))
        return address.is_global and not address.is_multicast and not address.is_reserved
    except ValueError:
        return False


def checked_url(value: str, purpose: str = "page") -> str:
    if not isinstance(value, str) or len(value) > 16384 or re.search(r"[\x00-\x20\\]", value):
        raise ParseError("链接格式不正确。")
    try:
        parts = urlsplit(value)
        if parts.scheme not in {"http", "https"} or not parts.hostname:
            raise ValueError
        if parts.username or parts.password or parts.port not in (None, 80, 443):
            raise ValueError
        host = parts.hostname.encode("idna").decode("ascii").lower().rstrip(".")
    except (ValueError, UnicodeError):
        raise ParseError("链接格式不正确。") from None
    allowed = {"page": PAGE_HOSTS, "media": MEDIA_HOSTS, "browser": BROWSER_HOSTS}[purpose]
    if not host_matches(host, allowed):
        raise ParseError("只支持抖音和小红书的公开作品链接。")
    # Upgrade platform HTTP links; never downgrade at redirects.
    return urlunsplit(("https", host, parts.path or "/", parts.query, ""))


def identify(url: str) -> ShareLink:
    url = checked_url(url)
    parts = urlsplit(url)
    host = parts.hostname or ""
    query = parse_qs(parts.query)
    if host_matches(host, ("douyin.com", "iesdouyin.com")):
        platform = "douyin"
        match = re.search(r"/(?:share/)?(video|note|slides)/(\d{15,25})(?:/|$)", parts.path)
        post_id = match.group(2) if match else next(
            (query[k][0] for k in ("modal_id", "aweme_id", "item_id")
             if k in query and re.fullmatch(r"\d{15,25}", query[k][0])), ""
        )
        kind = "images" if match and match.group(1) in {"note", "slides"} else "video"
        if not post_id and host != "v.douyin.com":
            raise ParseError("请复制具体抖音作品的分享链接，暂不支持主页、合集和直播。")
    else:
        platform = "xhs"
        match = re.search(r"/(?:explore|discovery/item|item)/([0-9a-fA-F]{20,32})(?:/|$)", parts.path)
        post_id = match.group(1) if match else ""
        kind = ""
        if not post_id and not host_matches(host, ("xhslink.com", "xhslink.cn")):
            raise ParseError("请复制具体小红书笔记的分享链接，暂不支持主页、搜索和合集。")
    return ShareLink(platform, url, post_id, kind)


def extract_share(text: str) -> ShareLink:
    for match in re.finditer(r"https?://[^\s<>\"'，。；！？、）】]+", text):
        value = match.group().rstrip(".,;!?)】）]}")
        try:
            return identify(value)
        except ParseError:
            continue
    raise ParseError("没有找到支持的作品链接，请粘贴抖音或小红书的完整分享文案。")
