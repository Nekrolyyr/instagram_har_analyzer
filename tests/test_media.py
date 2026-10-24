import base64
import csv
import json
import sqlite3

import pytest
from conftest import graphql_entry, media, write_har

from har_analyzer.config import Paths
from har_analyzer.filter import engine
from har_analyzer.ingest import pipeline as ingest
from har_analyzer.ingest.media_index import segment_of
from har_analyzer.browse import state as st
from har_analyzer.media import capture, download, files, har
from har_analyzer.media.capture import media_from_html, media_from_info, stop_reason
from har_analyzer.media.download import MediaOptions, post_url
from har_analyzer.media.har import Track
from har_analyzer.media.urls import cdn_key, expires_at, media_resources, parse_dash
from har_analyzer.restructure import pipeline as restructure

CDN = "https://instagram.fxyz1-1.fna.fbcdn.net"
EXPIRED = "oe=60000000"            # 2021
VALID = "oe=7FFFFFFF"              # 2038
IMAGE_PATH = "/v/t51.2885-15/111_n.jpg"
VIDEO_PATH = "/o1/v/t2/f2/m86/VIDEOTRACK.mp4"
AUDIO_PATH = "/o1/v/t2/f2/m78/AUDIOTRACK.mp4"
VIDEO = b"VIDEO-0123456789"        # 16 bytes
AUDIO = b"AUDIO1"


def manifest(video_len=len(VIDEO), audio_len=len(AUDIO)):
    return (
        '<?xml version="1.0"?><MPD xmlns="urn:mpeg:dash:schema:mpd:2011"><Period>'
        '<AdaptationSet contentType="video"><Representation bandwidth="900" width="720" height="1280" '
        f'FBContentLength="{video_len}"><BaseURL>{CDN}{VIDEO_PATH}?a=1&amp;{EXPIRED}</BaseURL></Representation>'
        '</AdaptationSet><AdaptationSet contentType="audio"><Representation bandwidth="60" '
        f'FBContentLength="{audio_len}"><BaseURL>{CDN}{AUDIO_PATH}?{EXPIRED}</BaseURL></Representation>'
        '</AdaptationSet></Period></MPD>')


def media_entry(path, body: bytes, query="", status=200, mime="video/mp4", headers=None):
    return {"startedDateTime": "2026-09-29T07:00:01.000Z",
            "request": {"method": "GET", "url": f"{CDN}{path}?{EXPIRED}{query}", "headers": [], "cookies": []},
            "response": {"status": status, "headers": headers or [],
                         "content": {"mimeType": mime, "encoding": "base64",
                                     "text": base64.b64encode(body).decode()}}}


def image_post(**extra):
    return media(image_versions2={"candidates": [
        {"url": f"{CDN}{IMAGE_PATH}?stp=dst-jpg_s320x320&{EXPIRED}", "width": 320, "height": 320},
        {"url": f"{CDN}{IMAGE_PATH}?stp=dst-jpg_s1080x1080&{EXPIRED}", "width": 1080, "height": 1080}]}, **extra)


def reel():
    return media(pk="3000000000000000002", code="ReelReelRee", product_type="clips", media_type=2,
                 video_dash_manifest=manifest(), video_versions=[],
                 image_versions2={"candidates": [{"url": f"{CDN}/v/cover.jpg?{EXPIRED}", "width": 1, "height": 1}]})


def posts_entry(*nodes):
    return graphql_entry("PolarisProfilePostsQuery", {"username": "owner_account"},
                         {"data": {"xdt_api__v1__feed__user_timeline_graphql_connection": {
                             "edges": [{"node": n} for n in nodes], "page_info": {"has_next_page": False}}}})


def build(tmp_path, entries) -> Paths:
    paths = Paths(root=tmp_path)
    write_har(paths.source / "session.har", entries)
    ingest.run(paths)
    engine.run(paths)
    restructure.run(paths)
    return paths


def report(paths):
    with (paths.data / "media" / "downloads.csv").open(encoding="utf-8") as fh:
        return {(r["code"], r["position"]): r for r in csv.DictReader(fh)}


# ---------------------------------------------------------------- urls


def test_cdn_key_ignores_signature_and_host_but_keeps_size():
    a = cdn_key(f"{CDN}{IMAGE_PATH}?stp=dst-jpg_s150x150&oh=1&oe=AA&_nc_ht=x")
    b = cdn_key(f"https://scontent-ams2-1.cdninstagram.com{IMAGE_PATH}?oe=BB&stp=dst-jpg_s150x150")
    assert a == b == f"{IMAGE_PATH}?stp=dst-jpg_s150x150"
    assert cdn_key(f"{CDN}{IMAGE_PATH}?stp=dst-webp") != a
    assert expires_at(f"{CDN}/x.mp4?oe=6AC81115") == 0x6AC81115


def test_parse_dash_and_carousel_positions():
    reps = parse_dash(manifest())
    assert [(r["role"], r["content_length"], r["width"]) for r in reps] == [("dash_video", 16, 720), ("dash_audio", 6, None)]
    assert reps[0]["url"].endswith(f"?a=1&{EXPIRED}")
    same_as_dash = {"url": f"{CDN}{VIDEO_PATH}?{VALID}", "width": 720, "height": 1280}
    progressive = {"url": f"{CDN}/o1/v/PROGRESSIVE.mp4?{VALID}", "width": 480, "height": 854}
    roles = [r["role"] for r in media_resources(media(video_versions=[same_as_dash, progressive],
                                                      video_dash_manifest=manifest()))]
    assert roles == ["video", "dash_video", "dash_audio"]           # the DASH track is no progressive file
    carousel = media(media_type=8, carousel_media=[image_post(pk="1"), reel()])
    positions = {(r["position"], r["role"]) for r in media_resources(carousel)}
    assert positions == {(1, "image"), (2, "image"), (2, "dash_video"), (2, "dash_audio")}


# ---------------------------------------------------------------- ingest converter


def test_segment_of_byte_ranges():
    assert segment_of(media_entry(VIDEO_PATH, VIDEO[4:], "&bytestart=4&byteend=15")) == {
        "cdn_key": VIDEO_PATH, "byte_start": 4, "byte_end": 15, "total_size": None, "mime_type": "video/mp4"}
    ranged = media_entry(VIDEO_PATH, VIDEO[:4], status=206,
                         headers=[{"name": "Content-Range", "value": "bytes 0-3/16"}])
    assert segment_of(ranged)["total_size"] == 16
    assert segment_of(media_entry(IMAGE_PATH, b"JPEG", mime="image/jpeg"))["total_size"] == 4
    not_base64 = media_entry(IMAGE_PATH, b"x", mime="image/jpeg")
    not_base64["response"]["content"].pop("encoding")
    assert segment_of(not_base64) is None


def test_track_coverage():
    seg = lambda a, b, total=None: {"byte_start": a, "byte_end": b, "total_size": total}
    assert Track({"content_length": 16}, [seg(0, 9), seg(4, 15)]).complete
    gap = Track({"content_length": 16}, [seg(0, 3), seg(8, 15)])
    assert not gap.complete and gap.covered == 4
    assert Track({}, [seg(0, 3, 4)]).complete


# ---------------------------------------------------------------- download

FRESH_IMAGE = f"{CDN}/v/fresh.webp?stp=dst-webp&{VALID}"
NO_SLEEP = dict(sleep=lambda s: None)
HAR_ONLY = dict(direct=False, browser=False, har=True)


def fresh(code="AbCdEfGhIjK"):
    return media(code=code, image_versions2={"candidates": [{"url": FRESH_IMAGE, "width": 1, "height": 1}]})


def post_page(obj) -> str:
    data = {"require": [["X", {"__bbox": {"result": {"data": {
        "xdt_api__v1__media__shortcode__web_info": {"items": [obj]}}}}}]]}
    return f'<html><script type="application/json" data-sjs>{json.dumps(data)}</script></html>'


@pytest.fixture
def no_ffmpeg(monkeypatch):
    monkeypatch.setattr(files.shutil, "which", lambda name: None)


@pytest.fixture
def cdn(monkeypatch):
    """Fake CDN: fresh URLs answer, everything else must not be requested."""
    requested = []

    def fetch(url, timeout):
        requested.append(url)
        assert url == FRESH_IMAGE
        return b"WEBP"

    monkeypatch.setattr(files, "fetch", fetch)
    return requested


class FakeCapture:
    opened: list = []
    answers: dict = {}

    def __init__(self, *args, **kwargs):
        pass

    def start(self):
        pass

    def close(self):
        pass

    def media(self, url, media_pk, code):
        FakeCapture.opened.append(url)
        answer = FakeCapture.answers[code]
        if isinstance(answer, Exception):
            raise answer
        return answer


@pytest.fixture
def browser(monkeypatch):
    FakeCapture.opened, FakeCapture.answers = [], {}
    monkeypatch.setattr(download, "BrowserCapture", FakeCapture)
    return FakeCapture


def test_post_url():
    assert post_url("owner_account", "reel", "C1") == "https://www.instagram.com/owner_account/reel/C1/"
    assert post_url("owner_account", "carousel", "C2") == "https://www.instagram.com/owner_account/p/C2/"
    assert post_url(None, "post", "C3") == "https://www.instagram.com/p/C3/"


def test_direct_reads_the_post_page(tmp_path, monkeypatch, cdn, browser):
    paths = build(tmp_path, [posts_entry(image_post())])        # captured URLs are expired
    pages = []
    monkeypatch.setattr(download, "fetch_page", lambda url, timeout: pages.append(url) or post_page(fresh()))
    assert download.run(paths, MediaOptions(), **NO_SLEEP) == {"direct": 1}
    assert pages == ["https://www.instagram.com/owner_account/p/AbCdEfGhIjK/"]
    assert cdn == [FRESH_IMAGE] and browser.opened == []
    assert (paths.data / "media" / "owner_account" / "2026-09-21_AbCdEfGhIjK.webp").read_bytes() == b"WEBP"
    row = report(paths)[("AbCdEfGhIjK", "0")]
    assert row["status"] == "direct" and row["url"] == pages[0]
    # Second run: the file exists, nothing is requested.
    monkeypatch.setattr(download, "fetch_page", lambda url, timeout: pytest.fail("page requested again"))
    assert download.run(paths, MediaOptions(), **NO_SLEEP) == {"direct": 1}


def test_browser_takes_over_when_pages_need_login(tmp_path, monkeypatch, cdn, browser):
    monkeypatch.setattr(download, "DIRECT_GIVE_UP", 1)
    paths = build(tmp_path, [posts_entry(image_post(), reel())])
    pages = []
    monkeypatch.setattr(download, "fetch_page", lambda url, timeout: pages.append(url) or "<html></html>")
    browser.answers = {"AbCdEfGhIjK": (fresh(), ""), "ReelReelRee": (None, "post not available (deleted or hidden)")}
    assert download.run(paths, MediaOptions(), **NO_SLEEP) == {"browser": 1, "missing": 1}
    assert len(pages) == 1                                      # gave up after the first empty page
    assert sorted(browser.opened) == ["https://www.instagram.com/owner_account/p/AbCdEfGhIjK/",
                                      "https://www.instagram.com/owner_account/reel/ReelReelRee/"]
    assert report(paths)[("ReelReelRee", "0")]["note"] == "browser: post not available (deleted or hidden)"


def test_browser_stop_leaves_the_rest_missing(tmp_path, cdn, browser):
    paths = build(tmp_path, [posts_entry(image_post(), reel())])
    browser.answers = {"AbCdEfGhIjK": st.BrowseStop(st.CHECKPOINT), "ReelReelRee": st.BrowseStop(st.CHECKPOINT)}
    counts = download.run(paths, MediaOptions(direct=False), **NO_SLEEP)
    assert counts == {"missing": 2} and len(browser.opened) == 1
    notes = {row["note"] for row in report(paths).values()}
    assert len(notes) == 1 and "run stopped (Checkpoint" in notes.pop()


def test_max_posts_caps_the_browser(tmp_path, cdn, browser):
    paths = build(tmp_path, [posts_entry(image_post(), reel())])
    browser.answers = {"ReelReelRee": (None, "x"), "AbCdEfGhIjK": (None, "x")}
    assert download.run(paths, MediaOptions(direct=False, max_posts=1), **NO_SLEEP) == {"missing": 2}
    assert len(browser.opened) == 1
    notes = sorted(row["note"] for row in report(paths).values())
    assert notes == ["browser: not reached (--max-posts)", "browser: x"]


def test_with_comments_selects_only_commented_posts(tmp_path):
    paths = build(tmp_path, [posts_entry(image_post(), reel()), graphql_entry(
        "PolarisPostCommentsContainerQuery", {"media_id": "3000000000000000002"},
        {"data": {"xdt_api__v1__media__media_id__comments__connection": {"edges": [
            {"node": {"__typename": "XDTCommentDict", "pk": "5001", "text": "nice", "created_at": 1790000100,
                      "user": {"pk": "100000000009", "id": "100000000009", "username": "fan"}}}],
            "page_info": {"has_next_page": False}}}})])
    conn = sqlite3.connect(paths.dataset_db)
    conn.row_factory = sqlite3.Row
    assert [p.code for p in download.select_posts(conn, MediaOptions(with_comments=True))] == ["ReelReelRee"]
    assert len(download.select_posts(conn, MediaOptions())) == 2


def test_capture_helpers():
    assert media_from_info(json.dumps({"items": [{"code": "X"}], "status": "ok"})) == {"code": "X"}
    assert media_from_info("<html>") is None
    assert media_from_html(post_page(fresh("Other")), "AbCdEfGhIjK") is None
    assert media_from_html(post_page(fresh()), "AbCdEfGhIjK")["code"] == "AbCdEfGhIjK"
    assert stop_reason(400, '{"message":"checkpoint_required"}') == st.CHECKPOINT
    assert stop_reason(401, "") == st.LOGGED_OUT
    assert stop_reason(429, "") == st.BLOCKED
    assert stop_reason(404, '{"message":"Media not found or unavailable"}') is None
    assert capture.APP_ID.isdigit()


def test_har_fallback_rebuilds_video_and_image(tmp_path, monkeypatch, no_ffmpeg):
    paths = build(tmp_path, [
        posts_entry(image_post(), reel()),
        media_entry(VIDEO_PATH, VIDEO[:10], "&bytestart=0&byteend=9"),
        media_entry(VIDEO_PATH, VIDEO[:10], "&bytestart=0&byteend=9"),     # looped: same range again
        media_entry(VIDEO_PATH, VIDEO[6:], "&bytestart=6&byteend=15"),
        media_entry(AUDIO_PATH, AUDIO, "&bytestart=0&byteend=5"),
        media_entry(IMAGE_PATH, b"JPEG-1080", "&stp=dst-jpg_s1080x1080", mime="image/jpeg"),
    ])
    assert download.run(paths, MediaOptions(**HAR_ONLY), **NO_SLEEP) == {"har": 2}
    out = paths.data / "media" / "owner_account"
    assert (out / "2026-09-21_AbCdEfGhIjK.jpg").read_bytes() == b"JPEG-1080"
    assert (out / "2026-09-21_ReelReelRee.mp4").read_bytes() == VIDEO
    assert (out / "2026-09-21_ReelReelRee.audio.m4a").read_bytes() == AUDIO
    assert report(paths)[("ReelReelRee", "0")]["note"] == "video and audio saved separately"
    assert not (paths.data / "media" / ".parts").exists()

    # A second run finds the files and reads nothing.
    monkeypatch.setattr(har, "extract_segments", lambda *a: pytest.fail("HAR read again"))
    assert download.run(paths, MediaOptions(**HAR_ONLY), **NO_SLEEP) == {"har": 2}


def test_partial_video_needs_flag(tmp_path, no_ffmpeg):
    paths = build(tmp_path, [posts_entry(reel()), media_entry(VIDEO_PATH, VIDEO[:10], "&bytestart=0&byteend=9")])
    assert download.run(paths, MediaOptions(**HAR_ONLY), **NO_SLEEP) == {"missing": 1}
    assert "partly in the HAR (10/16 bytes" in report(paths)[("ReelReelRee", "0")]["note"]
    assert download.run(paths, MediaOptions(**HAR_ONLY, partial=True), **NO_SLEEP) == {"har_partial": 1}
    out = paths.data / "media" / "owner_account" / "2026-09-21_ReelReelRee.mp4"
    assert out.read_bytes() == VIDEO[:10]
    assert "no audio track" in report(paths)[("ReelReelRee", "0")]["note"]


def test_whitelist_drops_resources_of_dropped_posts(tmp_path):
    paths = Paths(root=tmp_path)
    (tmp_path / "post_whitelist.txt").write_text("someone_else\n", encoding="utf-8")
    build(tmp_path, [posts_entry(image_post())])
    conn = sqlite3.connect(paths.dataset_db)
    assert conn.execute("SELECT COUNT(*) FROM media_resources").fetchone()[0] == 0
