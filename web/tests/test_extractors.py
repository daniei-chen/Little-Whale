import json
from pathlib import Path

import pytest

from app.extractors import balanced_json, douyin_post, fragments, page_payloads, xhs_post

FIXTURES = Path(__file__).resolve().parents[2] / "test" / "fixtures"
NOTE_ID = "65a1b2c3d4e5f6a7b8c9d0e1"


def test_real_douyin_video_router():
    source = json.loads((FIXTURES / "video_mobile_router.json").read_text(encoding="utf-8"))
    post = douyin_post(source, "7682785097179364069")
    assert post and len(post.assets) == 1
    assert post.assets[0].kind == "video"
    assert post.author and "熊" in post.title
    assert all("/playwm/" not in u for u in post.assets[0].urls)
    assert post.cover and "douyinpic.com" in post.cover.urls[0]


@pytest.mark.parametrize("fixture,post_id,count", [
    ("note_pace.json", "7683036663006886479", 46),
    ("note_live_pace.json", "7688220471892389105", 1),
])
def test_real_douyin_rsc_gallery(fixture, post_id, count):
    source = json.loads((FIXTURES / fixture).read_text(encoding="utf-8"))
    post = next((p for part in fragments(source["pace"]) if (p := douyin_post(part, post_id))), None)
    assert post and len(post.assets) == count
    assert all(a.kind == "image" for a in post.assets)
    assert post.post_id == post_id


def test_never_returns_recommended_post():
    data = {"aweme_list": [
        {"aweme_id": "1111111111111111111", "desc": "wrong", "images": [{"url_list": ["https://p3.douyinpic.com/wrong.jpg"]}]},
        {"aweme_id": "2222222222222222222", "desc": "correct", "images": [{"url_list": ["https://p3.douyinpic.com/right.jpg"]}]},
    ]}
    assert douyin_post(data, "2222222222222222222").title == "correct"
    assert douyin_post(data, "3333333333333333333") is None


def test_safe_js_values_preserve_quoted_words_and_braces():
    source = 'window.__INITIAL_STATE__ = {"title":"undefined } NaN", "x":undefined,"y":NaN};'
    data = balanced_json(source, source.index("="))
    assert data == {"title": "undefined } NaN", "x": None, "y": None}
    assert list(page_payloads(source)) == [data]


def xhs_note(video=False):
    note = {
        "noteId": NOTE_ID, "title": "测试笔记", "type": "video" if video else "normal",
        "user": {"nickName": "作者"},
        "imageList": [{"url": "https://sns-webpic-qc.xhscdn.com/notes_pre_post/1040gfixture!h5_1080jpg"}],
    }
    if video:
        note["video"] = {"consumer": {"originVideoKey": "1040gfixture/source.mp4"}, "media": {"stream": {"h264": [{"masterUrl": "https://sns-video-bd.xhscdn.com/fallback.mp4"}]}}}
    return note


@pytest.mark.parametrize("mobile", [True, False])
@pytest.mark.parametrize("video", [True, False])
def test_xhs_mobile_and_desktop_video_and_gallery(mobile, video):
    note = xhs_note(video)
    payload = {"noteData": {"data": {"noteData": note}}} if mobile else {"note": {"noteDetailMap": {NOTE_ID: {"note": note}}}}
    post = xhs_post(payload, NOTE_ID)
    assert post and post.title == "测试笔记" and post.author == "作者"
    assert post.assets[0].kind == ("video" if video else "image")
    if video:
        assert "source.mp4" in post.assets[0].urls[0]
    else:
        assert "!h5" not in post.assets[0].urls[0]
        assert "format/jpg" in post.assets[0].urls[0]


def test_xhs_wrong_note_and_empty_login_shell_fail():
    assert xhs_post({"note": {"noteDetailMap": {NOTE_ID: {"note": xhs_note()}}}}, "0" * 24) is None
    assert xhs_post({"note": {"currentNoteId": "undefined"}}, NOTE_ID) is None


def test_xhs_keeps_image_order():
    note = xhs_note()
    note["imageList"].append({"url": "https://sns-img-bd.xhscdn.com/another.jpg"})
    post = xhs_post({"noteData": {"data": {"noteData": note}}}, NOTE_ID)
    assert len(post.assets) == 2 and "another.jpg" in post.assets[1].urls[0]
