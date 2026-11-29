"""Pure extraction, adapted from Little Whale's Dart adapters.

No JavaScript evaluation, file IO, platform login or media downloads here.
Always match the requested work ID; recommendations must never win by order.
"""
import html
import json
import re
from urllib.parse import quote, urlsplit, urlunsplit

from .models import Asset, Post
from .security import checked_url


def text(value):
    return re.sub(r"\s+", " ", str(value or "")).strip()[:500]


def unique(values):
    return tuple(dict.fromkeys(v for v in values if v))


def record(value):
    return value if isinstance(value, dict) else {}


def media_url(value):
    if not isinstance(value, str):
        return ""
    if value.startswith("//"):
        value = "https:" + value
    try:
        return checked_url(html.unescape(value), "media")
    except Exception:
        return ""


def urls(value):
    if isinstance(value, str):
        return [media_url(value)] if media_url(value) else []
    if isinstance(value, list):
        return list(unique(u for item in value for u in urls(item)))
    if isinstance(value, dict):
        result = []
        for key in ("url_list", "urlList", "urlDefault", "url", "src", "masterUrl", "mainUrl"):
            result.extend(urls(value.get(key)))
        return list(unique(result))
    return []


def balanced_json(source, start):
    """Read a JSON/JS data literal without truncating braces inside strings."""
    match = re.search(r"[\[{]", source[start:])
    if not match:
        return None
    begin = start + match.start()
    stack, quote_char, escaped = [], "", False
    for i in range(begin, len(source)):
        char = source[i]
        if quote_char:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == quote_char:
                quote_char = ""
        elif char in "\"'":
            quote_char = char
        elif char in "[{":
            stack.append(char)
        elif char in "]}":
            if not stack or (stack.pop(), char) not in (("[", "]"), ("{", "}")):
                return None
            if not stack:
                raw = source[begin:i + 1]
                # Replace only bare JS values, never text inside quoted strings.
                raw = re.sub(
                    r'"(?:[^"\\]|\\.)*"|\b(?:undefined|NaN|Infinity)\b',
                    lambda m: m[0] if m[0].startswith('"') else "null", raw,
                )
                try:
                    return json.loads(raw)
                except ValueError:
                    return None
    return None


def fragments(source):
    """RSC flight streams contain independently JSON-encoded frames."""
    decoder = json.JSONDecoder()
    cursor = 0
    while cursor < len(source):
        match = re.search(r"[\[{]", source[cursor:])
        if not match:
            return
        start = cursor + match.start()
        try:
            value, cursor = decoder.raw_decode(source, start)
            yield value
        except ValueError:
            cursor = start + 1


def objects(value):
    stack = [value]
    visited = 0
    while stack and visited < 100000:
        visited += 1
        node = stack.pop()
        if isinstance(node, dict):
            yield node
            stack.extend(reversed(list(node.values())))
        elif isinstance(node, list):
            stack.extend(reversed(node))
        elif isinstance(node, str) and any(k in node for k in ('"awemeId"', '"aweme_id"', '"noteId"')):
            stack.extend(fragments(node))


def page_payloads(source):
    for match in re.finditer(r"(?:window\.)?(?:_ROUTER_DATA|__INITIAL_STATE__|__pace_f|RENDER_DATA)\s*=", source):
        value = balanced_json(source, match.end())
        if value is not None:
            yield value
    # RSC push calls and percent-encoded RENDER_DATA are separate script forms.
    for match in re.finditer(r"(?:__pace_f|__next_f)\.push\s*\(", source):
        value = balanced_json(source, match.end())
        if value is not None:
            yield value
    for match in re.finditer(r'<script[^>]+id=["\'](?:RENDER_DATA|__NEXT_DATA__)["\'][^>]*>(.*?)</script>', source, re.S):
        from urllib.parse import unquote
        try:
            yield json.loads(unquote(html.unescape(match[1])))
        except ValueError:
            continue


def douyin_post(payload, post_id):
    for item in objects(payload):
        found_id = str(item.get("aweme_id") or item.get("awemeId") or item.get("group_id_str") or "")
        if found_id != post_id:
            continue
        video = record(item.get("video"))
        author = record(item.get("author"))
        title = text(item.get("desc") or item.get("caption")) or "抖音作品"
        post = Post("douyin", post_id, title, text(author.get("nickname") or item.get("ownerNickname")))
        for index, image in enumerate(item.get("images") or []):
            image_urls = urls(image)
            if image_urls:
                post.assets.append(Asset("image", tuple(image_urls), "https://www.douyin.com/", f"{title}-{index + 1}"))
        cover_urls = urls(video.get("cover") or video.get("origin_cover") or video.get("originCover"))
        if cover_urls:
            post.cover = Asset("image", tuple(cover_urls), "https://www.douyin.com/", title + "-封面")
        if post.assets:
            return post
        candidates = []
        video_id = ""
        for key in ("play_addr_h264", "playAddrH264", "play_addr", "playAddr", "play_addr_265", "play_addr_bytevc1"):
            address = video.get(key)
            if isinstance(address, dict):
                video_id = video_id or str(address.get("uri") or "")
            candidates.extend(urls(address))
        clean = [u.replace("/playwm/", "/play/") for u in candidates if "/playwm/" in u]
        if re.fullmatch(r"[A-Za-z0-9_-]{8,150}", video_id):
            clean.extend([
                f"https://www.douyin.com/aweme/v1/play/?video_id={quote(video_id)}&ratio=1080p&line=0",
                f"https://aweme.snssdk.com/aweme/v1/play/?video_id={quote(video_id)}&ratio=1080p&line=0",
            ])
        candidates = list(unique(clean + [u for u in candidates if "/playwm/" not in u]))
        if candidates:
            post.assets = [Asset("video", tuple(candidates), "https://www.douyin.com/", title)]
            return post
    return None


def xhs_images(image):
    original = urls(image.get("urlDefault") or image.get("url") or image.get("infoList"))
    result = []
    for url in original:
        parts = urlsplit(url)
        match = re.search(r"(?:notes_pre_post/)?(?:spectrum/)?(?:1040g|1040|[A-Za-z0-9_-]{20,})[^!?/]*$", parts.path)
        if "notes_pre_post/" in parts.path:
            tail = parts.path.split("notes_pre_post/", 1)[1].split("!", 1)[0]
            result.extend(f"https://{host}/notes_pre_post/{tail}?imageView2/format/jpg" for host in ("sns-img-hw.xhscdn.com", "sns-img-bd.xhscdn.com"))
        elif match and "1040" in match[0]:
            tail = match[0].split("!", 1)[0]
            result.append(f"https://sns-img-hw.xhscdn.com/{tail}?imageView2/format/jpg")
        # Retain a working fallback if original-image CDNs stop responding.
        # The UI does not promise every fallback is watermark-free.
        result.append(url)
    return unique(media_url(u) for u in result)


def xhs_post(payload, post_id):
    candidates = []
    for node in objects(payload):
        detail_map = node.get("noteDetailMap") or node.get("note_detail_map")
        if isinstance(detail_map, dict) and isinstance(detail_map.get(post_id), dict):
            candidates.insert(0, detail_map[post_id].get("note") or {})
        found_id = str(node.get("noteId") or node.get("note_id") or "")
        if found_id == post_id and (node.get("imageList") or node.get("video")):
            candidates.append(node)
        # New mobile SSR sometimes omits noteId on the direct noteData object.
        nd = node.get("noteData")
        if isinstance(nd, dict) and isinstance(nd.get("data"), dict):
            for key in ("noteData", "note", "noteInfo"):
                note = nd["data"].get(key)
                if isinstance(note, list):
                    candidates.extend(n for n in note if isinstance(n, dict))
                elif isinstance(note, dict):
                    candidates.append(note)
    for note in candidates:
        found_id = str(note.get("noteId") or note.get("note_id") or post_id)
        if found_id != post_id:
            continue
        title = text(note.get("title") or note.get("desc")) or "小红书笔记"
        user = record(note.get("user"))
        post = Post("xhs", post_id, title, text(user.get("nickname") or user.get("nickName")))
        images = [im for im in (note.get("imageList") or []) if isinstance(im, dict)]
        video = record(note.get("video"))
        stream = record(record(video.get("media")).get("stream"))
        video_urls = []
        origin = video.get("originVideoKey") or record(video.get("consumer")).get("originVideoKey")
        if isinstance(origin, str) and origin and not origin.startswith(("/", "http")):
            video_urls.extend(f"https://{host}/{origin}" for host in ("sns-video-bd.xhscdn.com", "sns-video-hw.xhscdn.com"))
        codec = ""
        if video_urls:
            codec = "original"
        # Prefer the source object, then the typically clean HEVC stream.
        for encoding in ("h265", "h264"):
            found = urls(stream.get(encoding))
            if found:
                codec = codec or encoding
                video_urls.extend(found)
        if video_urls and (note.get("type") == "video" or not images):
            post.assets = [Asset("video", unique(video_urls), "https://www.xiaohongshu.com/", title, codec)]
            if codec == "h265":
                post.warnings.append("此视频优先使用 HEVC 原片；浏览器若无法播放，可下载后用本地播放器打开。")
            if not origin:
                post.warnings.append("平台未提供原始视频对象，已使用可用播放流，水印和画质以资源本身为准。")
        else:
            for i, image in enumerate(images):
                image_urls = xhs_images(image)
                if image_urls:
                    post.assets.append(Asset("image", image_urls, "https://www.xiaohongshu.com/", f"{title}-{i + 1}"))
            if any("h5_" in u for asset in post.assets for u in asset.urls):
                post.warnings.append("优先获取原图；原图节点不可用时会尝试平台分享图，水印以实际资源为准。")
        if images and urls(images[0]):
            post.cover = Asset("image", tuple(urls(images[0])), "https://www.xiaohongshu.com/", title + "-封面")
        if post.assets:
            return post
    return None
