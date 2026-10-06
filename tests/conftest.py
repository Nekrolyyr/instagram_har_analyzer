"""Synthetic HAR builders. All ids and names are fake – never commit real capture data."""

import base64
import json
from pathlib import Path
from urllib.parse import urlencode

import pytest

from har_analyzer.config import Paths

VIEWER = "900000000001"
OWNER = "100000000001"
FAN = "100000000002"
COMMENTER = "100000000003"
COAUTHOR = "100000000004"
MEDIA_PK = "3000000000000000001"
SHORTCODE = "AbCdEfGhIjK"


def user(pk, username=None, **extra):
    return {"pk": pk, "id": pk, "username": username or f"user_{pk[-3:]}",
            "full_name": f"Full {pk[-3:]}", "is_verified": False, "is_private": False,
            "__typename": "XDTUserDict", **extra}


def media(pk=MEDIA_PK, owner=OWNER, code=SHORTCODE, **extra):
    base = {
        "__typename": "XDTMediaDict", "pk": pk, "id": f"{pk}_{owner}", "code": code,
        "taken_at": 1790000000, "media_type": 1, "product_type": "feed",
        "user": user(owner, "owner_account"), "owner_id": {"pk": owner, "id": owner},
        "caption": {"text": "hello", "pk": "1", "created_at": 1790000000},
        "like_count": 10, "comment_count": 2, "media_repost_count": 1, "has_liked": True,
        "top_likers": ["fan_account"], "coauthor_producers": [], "location": None,
    }
    base.update(extra)
    return base


def graphql_entry(name, variables, response, viewer=VIEWER, ts="2026-09-29T07:00:00.000Z",
                  b64=False, path="/graphql/query"):
    body = urlencode({"fb_api_req_friendly_name": name, "doc_id": "123",
                      "variables": json.dumps(variables), "fb_dtsg": "SECRET"})
    return _entry("POST", f"https://www.instagram.com{path}", response, viewer, ts, b64,
                  post_text=body, mime="text/javascript")


def rest_entry(path, response, viewer=VIEWER, ts="2026-09-29T07:00:00.000Z", method="GET"):
    return _entry(method, f"https://www.instagram.com{path}", response, viewer, ts, False,
                  mime="application/json")


def static_entry(url, mime="image/jpeg"):
    return {"startedDateTime": "2026-09-29T07:00:00.000Z",
            "request": {"method": "GET", "url": url, "headers": [], "cookies": []},
            "response": {"status": 200, "content": {"mimeType": mime, "text": "xxx"}}}


def html_entry(path, payloads: dict, viewer=VIEWER):
    scripts = "".join(
        f'<script type="application/json" data-content-len="1" data-sjs>'
        f'{json.dumps({"require": [["X", {"__bbox": {"result": {"data": {k: v}}}}]]})}</script>'
        for k, v in payloads.items())
    return _entry("GET", f"https://www.instagram.com{path}", f"<html><body>{scripts}</body></html>",
                  viewer, "2026-09-29T07:00:00.000Z", False, mime="text/html", raw=True)


def _entry(method, url, response, viewer, ts, b64, post_text=None, mime="application/json", raw=False):
    text = response if raw else json.dumps(response)
    content = {"mimeType": mime, "text": text}
    if b64:
        content = {"mimeType": mime, "encoding": "base64",
                   "text": base64.b64encode(text.encode()).decode()}
    request = {"method": method, "url": url, "headers": [{"name": "X-CSRFToken", "value": "SECRET"}],
               "cookies": [{"name": "ds_user_id", "value": viewer}, {"name": "sessionid", "value": "SECRET"}]}
    if post_text is not None:
        request["postData"] = {"mimeType": "application/x-www-form-urlencoded", "text": post_text}
    return {"startedDateTime": ts, "request": request, "response": {"status": 200, "content": content}}


def write_har(path: Path, entries: list) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"log": {"version": "1.2", "creator": {"name": "test"}, "entries": entries}}),
                    encoding="utf-8")
    return path


def sample_entries() -> list:
    """A small session: open a profile, its posts, one post with comments/likers, follower lists."""
    return [
        static_entry("https://instagram.fach1-1.fna.fbcdn.net/v/x.jpg"),
        static_entry("https://static.cdninstagram.com/rsrc.php/a.js", "application/x-javascript"),
        rest_entry("/ajax/bz", {"ok": 1}, method="POST"),
        graphql_entry("PolarisProfilePageContentQuery", {"id": OWNER, "__relay_internal__pv__X": True},
                      {"data": {"user": user(OWNER, "owner_account", follower_count=500, following_count=3,
                                             media_count=7, biography="bio",
                                             friendship_status={"following": True},
                                             mutual_followers_count=1),
                                "viewer": {"user": {"id": VIEWER, "pk": VIEWER}}},
                       "extensions": {"server_metadata": {"request_start_time_ms": 1}}}),
        graphql_entry("PolarisProfilePostsQuery", {"username": "owner_account"},
                      {"data": {"xdt_api__v1__feed__user_timeline_graphql_connection": {
                          "edges": [{"node": media(coauthor_producers=[user(COAUTHOR, "coauthor_account")])},
                                    {"node": media(pk="3000000000000000002", code="ZzZzZzZzZzZ",
                                                   product_type="clips", media_type=2, top_likers=[])}],
                          "page_info": {"has_next_page": False}}}}, b64=True),
        graphql_entry("PolarisPostCommentsContainerQuery", {"media_id": MEDIA_PK},
                      {"data": {"xdt_api__v1__media__media_id__comments__connection": {"edges": [
                          {"node": {"__typename": "XDTCommentDict", "pk": "5001", "text": "nice",
                                    "created_at": 1790000100, "comment_like_count": 3,
                                    "child_comment_count": 1, "parent_comment_id": None,
                                    "user": user(COMMENTER, "commenter_account")}},
                          {"node": {"__typename": "XDTCommentDict", "pk": "5002", "text": "own comment",
                                    "created_at": 1790000200, "comment_like_count": 0,
                                    "child_comment_count": 0, "parent_comment_id": None,
                                    "user": user(VIEWER, "viewer_account")}},
                      ], "page_info": {"has_next_page": False}}}}),
        rest_entry(f"/api/v1/media/{MEDIA_PK}/likers/",
                   {"users": [user(FAN, "fan_account"), user(VIEWER, "viewer_account")],
                    "user_count": 2, "status": "ok"}),
        rest_entry(f"/api/v1/friendships/{OWNER}/followers/?count=12",
                   {"users": [user(FAN, "fan_account"), user(VIEWER, "viewer_account")],
                    "has_more": True, "next_max_id": "12", "status": "ok"}),
        rest_entry(f"/api/v1/friendships/{OWNER}/following/?count=12",
                   {"users": [user(COAUTHOR, "coauthor_account")], "has_more": False, "status": "ok"}),
        rest_entry("/api/v1/friendships/show_many/",
                   {"friendship_statuses": {OWNER: {"following": True}}, "status": "ok"}, method="POST"),
        graphql_entry("QuickPromotionSupportIGSchemaBatchFetchQuery", {}, {"data": {"ig_quick_promotion_batch_fetch_root": []}}),
        graphql_entry("PolarisStoriesV3SeenMutation", {"reelId": OWNER}, {"data": {"xdt_mark_story_reel_seen": {}}}),
        html_entry(f"/p/{SHORTCODE}/", {"xdt_api__v1__media__shortcode__web_info": {"items": [media(like_count=11)]}}),
    ]


@pytest.fixture
def project(tmp_path) -> Paths:
    paths = Paths(root=tmp_path)
    write_har(paths.source / "session1.har", sample_entries())
    return paths


@pytest.fixture
def dataset(project) -> Paths:
    """``project`` run through all three stages (unfiltered: no post_whitelist.txt)."""
    from har_analyzer.filter import engine
    from har_analyzer.ingest import pipeline as ingest
    from har_analyzer.restructure import pipeline as restructure

    ingest.run(project)
    engine.run(project)
    restructure.run(project)
    return project


def small_dataset(paths: Paths, **tables) -> Paths:
    """Write a stage 3 dataset directly from row tuples, e.g. ``follows=[(follower, followee, source)]``.

    Columns that are not given stay NULL. Supported keys: users (user_id, username, follower_count),
    media (media_pk, code, owner_id, caption), media_authors (media_pk, user_id, role),
    likes (media_pk, user_id), comments (comment_pk, media_pk, user_id, parent_comment_pk, text),
    follows (follower_id, followee_id, source), mentions (source_pk, media_pk, author_id, mentioned_user_id).
    """
    import sqlite3
    from har_analyzer.restructure.pipeline import load_schema

    columns = {
        "users": "user_id, username, follower_count",
        "media": "media_pk, code, owner_id, caption",
        "media_authors": "media_pk, user_id, role",
        "likes": "media_pk, user_id",
        "comments": "comment_pk, media_pk, user_id, parent_comment_pk, text",
        "follows": "follower_id, followee_id, source",
        "mentions": "source_pk, media_pk, author_id, mentioned_user_id",
    }
    paths.data.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(paths.dataset_db)
    conn.executescript(load_schema())
    for table, rows in tables.items():
        cols = columns[table]
        extra = ", source_type, mentioned_username" if table == "mentions" else ""
        for row in rows:
            values = list(row) + (["comment", f"name_{row[3]}"] if table == "mentions" else [])
            marks = ",".join("?" * len(values))
            conn.execute(f"INSERT INTO {table} ({cols}{extra}) VALUES ({marks})", values)
    conn.execute("INSERT INTO build_info VALUES ('built_at', '2026-10-06T00:00:00+00:00')")
    conn.commit()
    conn.close()
    return paths
