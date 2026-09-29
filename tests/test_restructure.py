import json
import sqlite3

import pytest
from conftest import COAUTHOR, COMMENTER, FAN, MEDIA_PK, OWNER, SHORTCODE, VIEWER, graphql_entry, media, \
    sample_entries, user, write_har

from har_analyzer.filter import engine
from har_analyzer.ingest import pipeline as ingest
from har_analyzer.restructure import pipeline as restructure
from har_analyzer.restructure.shapes import media_kind, media_owner, media_pk_of, parse_media


def build(project):
    ingest.run(project)
    engine.run(project)
    restructure.run(project)
    conn = sqlite3.connect(project.dataset_db)
    conn.row_factory = sqlite3.Row
    return conn


def test_shapes():
    assert media_pk_of("123_456") == "123"
    assert media_kind("clips", 2) == "reel"
    assert media_kind("carousel_container", 8) == "carousel"
    assert media_kind("feed", 1) == "post"
    assert media_owner({"id": "1_42"}) == {"user_id": "42"}
    assert parse_media(media())["owner_id"] == OWNER


def test_profile_row(project):
    conn = build(project)
    row = conn.execute("SELECT * FROM v_profile WHERE user_id = ?", (OWNER,)).fetchone()
    assert row["username"] == "owner_account"
    assert row["follower_count"] == 500 and row["profile_fetched"] == 1
    assert json.loads(row["follower_ids"]) == [FAN]            # viewer excluded
    assert json.loads(row["follows_ids"]) == [COAUTHOR]
    assert set(json.loads(row["media_ids"])) == {MEDIA_PK, "3000000000000000002"}


def test_media_row(project):
    conn = build(project)
    row = conn.execute("SELECT * FROM v_media WHERE media_pk = ?", (MEDIA_PK,)).fetchone()
    assert row["code"] == SHORTCODE and row["kind"] == "post"
    assert row["like_count"] == 11                              # same timestamp: last processed (HTML) wins
    assert set(json.loads(row["author_ids"])) == {OWNER, COAUTHOR}
    assert json.loads(row["like_user_ids"]) == [FAN]            # likers + resolved top_likers, no viewer
    assert json.loads(row["comment_user_ids"]) == [COMMENTER]   # viewer comment dropped
    reel = conn.execute("SELECT kind FROM media WHERE media_pk = '3000000000000000002'").fetchone()
    assert reel["kind"] == "reel"


def test_viewer_fully_excluded(project):
    conn = build(project)
    assert conn.execute("SELECT COUNT(*) FROM users WHERE user_id = ?", (VIEWER,)).fetchone()[0] == 0
    for table, cols in [("follows", ("follower_id", "followee_id")), ("likes", ("user_id",)),
                        ("comments", ("user_id",))]:
        where = " OR ".join(f"{c} = ?" for c in cols)
        assert conn.execute(f"SELECT COUNT(*) FROM {table} WHERE {where}", (VIEWER,) * len(cols)).fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM extract_errors").fetchone()[0] == 0


def test_coverage_view(project):
    conn = build(project)
    row = conn.execute("SELECT expected, collected FROM v_coverage WHERE entity_id = ? AND relation = 'followers'",
                       (OWNER,)).fetchone()
    assert tuple(row) == (500, 1)


def test_newest_capture_wins_regardless_of_order(project):
    entries = [
        graphql_entry("PolarisProfilePageContentQuery", {"id": OWNER},
                      {"data": {"user": user(OWNER, "renamed_account", follower_count=999)}},
                      ts="2026-09-30T00:00:00.000Z"),
        graphql_entry("PolarisProfilePageContentQuery", {"id": OWNER},
                      {"data": {"user": user(OWNER, "old_account", follower_count=1)}},
                      ts="2026-09-01T00:00:00.000Z"),
    ]
    write_har(project.source / "later.har", entries)
    conn = build(project)
    row = conn.execute("SELECT username, follower_count FROM users WHERE user_id = ?", (OWNER,)).fetchone()
    assert tuple(row) == ("renamed_account", 999)
    history = {r[0] for r in conn.execute("SELECT username FROM username_history WHERE user_id = ?", (OWNER,))}
    assert history == {"owner_account", "renamed_account", "old_account"}


def test_rebuild_is_deterministic(project):
    conn = build(project)
    first = conn.execute("SELECT COUNT(*) FROM likes").fetchone()[0]
    conn.close()
    restructure.run(project)
    conn = sqlite3.connect(project.dataset_db)
    assert conn.execute("SELECT COUNT(*) FROM likes").fetchone()[0] == first


@pytest.mark.parametrize("key", ["ad", "carousel_media"])
def test_ads_and_carousel_children_are_not_media(project, key):
    feed = {"data": {"xdt_api__v1__feed__timeline__connection": {"edges": [
        {"node": {key: {"items": [media(pk="3999999999999999999", code="ADADADADADA")]}}}]}}}
    write_har(project.source / "feed.har", [graphql_entry("PolarisFeedTimelineRootV2Query", {}, feed)])
    conn = build(project)
    assert conn.execute("SELECT COUNT(*) FROM media WHERE code = 'ADADADADADA'").fetchone()[0] == 0
