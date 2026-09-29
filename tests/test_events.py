"""Timestamps plan steps 1-5: sightings, time fields, observation windows, mentions, v_events."""

import sqlite3

import pytest
from conftest import COMMENTER, FAN, MEDIA_PK, OWNER, VIEWER, graphql_entry, media, sample_entries, user, \
    write_har

from har_analyzer.filter import engine
from har_analyzer.ingest import pipeline as ingest
from har_analyzer.restructure import pipeline as restructure
from har_analyzer.restructure.mentions import extract_usernames

T1, T2 = "2026-09-29T07:00:00.000Z", "2026-10-05T12:00:00.000Z"


def build(project):
    ingest.run(project)
    engine.run(project)
    restructure.run(project)
    conn = sqlite3.connect(project.dataset_db)
    conn.row_factory = sqlite3.Row
    return conn


def comment(pk, text, user_obj, created_at=1790000100, parent=None, edited=False):
    return {"__typename": "XDTCommentDict", "pk": pk, "text": text, "created_at": created_at,
            "comment_like_count": 0, "child_comment_count": 0, "parent_comment_id": parent,
            "is_edited": edited, "user": user_obj}


def comments_entry(nodes, ts=T1):
    return graphql_entry("PolarisPostCommentsContainerQuery", {"media_id": MEDIA_PK},
                         {"data": {"xdt_api__v1__media__media_id__comments__connection": {
                             "edges": [{"node": n} for n in nodes], "page_info": {"has_next_page": False}}}},
                         ts=ts)


def posts_entry(items, ts=T1):
    return graphql_entry("PolarisProfilePostsQuery", {"username": "owner_account"},
                         {"data": {"xdt_api__v1__feed__user_timeline_graphql_connection": {
                             "edges": [{"node": m} for m in items], "page_info": {"has_next_page": False}}}},
                         ts=ts)


# ------------------------------------------------------------------ step 1 + 2: sightings

def test_duplicate_frames_keep_all_sightings(project):
    write_har(project.source / "later.har", [dict(e, startedDateTime=T2) for e in sample_entries()])
    ingest.run(project)
    frames = sqlite3.connect(project.frames_db)
    n_frames = frames.execute("SELECT COUNT(*) FROM frames").fetchone()[0]
    n_seen, n_files = frames.execute(
        "SELECT COUNT(*), COUNT(DISTINCT source_file) FROM frame_sightings").fetchone()
    assert n_seen == 2 * n_frames and n_files == 2
    engine.run(project)
    kept = sqlite3.connect(project.filtered_db)
    assert kept.execute("SELECT COUNT(*) FROM frame_sightings").fetchone()[0] == \
        2 * kept.execute("SELECT COUNT(*) FROM filtered_frames").fetchone()[0]


def test_old_ingest_version_is_reingested(project):
    ingest.run(project)
    conn = sqlite3.connect(project.frames_db)
    conn.execute("UPDATE ingested_files SET ingest_version = 1")
    conn.execute("DELETE FROM frame_sightings")
    conn.commit()
    stats = ingest.run(project)[0]
    assert not stats.skipped
    assert conn.execute("SELECT COUNT(*) FROM frame_sightings").fetchone()[0] > 0


def test_viewer_username_recorded(project):
    write_har(project.source / "session1.har", sample_entries() + [graphql_entry(
        "PolarisProfilePageContentQuery", {"id": VIEWER},
        {"data": {"user": user(VIEWER, "viewer_account"), "viewer": {"user": {"id": VIEWER}}}})])
    ingest.run(project)
    conn = sqlite3.connect(project.frames_db)
    assert conn.execute("SELECT username FROM viewers WHERE viewer_id = ?", (VIEWER,)).fetchone()[0] == \
        "viewer_account"


# ------------------------------------------------------------------ step 3: observation window

def test_last_seen_comes_from_later_identical_capture(project):
    write_har(project.source / "later.har", [dict(e, startedDateTime=T2) for e in sample_entries()])
    conn = build(project)
    row = conn.execute("SELECT first_seen, last_seen FROM follows WHERE follower_id = ? AND followee_id = ?",
                       (FAN, OWNER)).fetchone()
    assert (row["first_seen"], row["last_seen"]) == (T1, T2)
    assert conn.execute("SELECT last_seen FROM users WHERE user_id = ?", (OWNER,)).fetchone()[0] == T2


# ------------------------------------------------------------------ step 2: new fields

def test_caption_and_comment_edit_fields(project):
    edited = media(caption={"text": "x", "pk": "9", "created_at": 1790009999}, caption_is_edited=True)
    write_har(project.source / "session1.har", [
        posts_entry([edited]), comments_entry([comment("5001", "hi", user(COMMENTER), edited=True)])])
    conn = build(project)
    m = conn.execute("SELECT caption_created_at, caption_is_edited FROM media WHERE media_pk = ?",
                     (MEDIA_PK,)).fetchone()
    assert tuple(m) == (1790009999, 1)
    assert conn.execute("SELECT is_edited FROM comments WHERE comment_pk = '5001'").fetchone()[0] == 1


# ------------------------------------------------------------------ step 4: mentions

@pytest.mark.parametrize("text, expected", [
    ("@Alice.B hi", ["alice.b"]),
    ("thanks @bob_1. and @bob_1!", ["bob_1"]),
    ("mail me: me@example.com", []),
    ("@a @b @a", ["a", "b"]),
    ("no mentions", []),
    (None, []),
])
def test_extract_usernames(text, expected):
    assert extract_usernames(text) == expected


def test_mentions_resolution_times_and_viewer_exclusion(project):
    caption = {"text": "with @fan_account and @unknown_person", "pk": "9", "created_at": 1790000000}
    write_har(project.source / "session1.har", [
        posts_entry([media(caption=caption, caption_is_edited=False, taken_at=1790000005),
                     media(pk="3000000000000000002", code="EdItEdCaPtI", taken_at=1790000000,
                           caption={"text": "edited @fan_account", "pk": "8", "created_at": 1790500000},
                           caption_is_edited=True)]),
        comments_entry([comment("5001", "@fan_account @viewer_account look", user(COMMENTER, "commenter_account")),
                        comment("5003", "context", user(FAN, "fan_account"))]),
        graphql_entry("PolarisProfilePageContentQuery", {"id": VIEWER},
                      {"data": {"user": user(VIEWER, "viewer_account")}}),
    ])
    conn = build(project)
    rows = {(r["source_type"], r["source_pk"], r["mentioned_username"]): r for r in conn.execute("SELECT * FROM mentions")}
    assert set(rows) == {("caption", MEDIA_PK, "fan_account"), ("caption", MEDIA_PK, "unknown_person"),
                         ("caption", "3000000000000000002", "fan_account"), ("comment", "5001", "fan_account")}
    assert rows[("caption", MEDIA_PK, "fan_account")]["mentioned_user_id"] == FAN
    assert rows[("caption", MEDIA_PK, "unknown_person")]["mentioned_user_id"] is None
    assert rows[("caption", MEDIA_PK, "fan_account")]["created_at"] == 1790000005       # publish time
    assert rows[("caption", "3000000000000000002", "fan_account")]["created_at"] is None  # edited -> no time
    assert rows[("comment", "5001", "fan_account")]["author_id"] == COMMENTER


# ------------------------------------------------------------------ step 5: v_events

def test_events_contain_only_exact_actions(project):
    edited = media(pk="3000000000000000002", code="EdItEdCaPtI", taken_at=1790000000,
                   caption={"text": "x", "pk": "8", "created_at": 1790500000}, caption_is_edited=True)
    write_har(project.source / "session1.har", sample_entries() + [
        posts_entry([edited]),
        comments_entry([comment("5001", "top", user(COMMENTER, "commenter_account"), 1790000100),
                        comment("5009", "@commenter_account reply", user(FAN, "fan_account"), 1790000200,
                                parent="5001"),
                        comment("5010", "orphan reply", user(FAN, "fan_account"), 1790000300,
                                parent="4999")])])
    conn = build(project)
    events = {(r["event_type"], r["comment_pk"] or r["media_pk"]): r for r in conn.execute("SELECT * FROM v_events")}
    types = {t for t, _ in events}
    assert types <= {"post", "reel", "caption_edit", "comment", "reply", "mention"}
    assert not {"like", "follow", "tag", "repost"} & types

    post = events[("post", MEDIA_PK)]
    assert post["occurred_at"] == "2026-09-21T14:13:20Z" and post["actor_id"] == OWNER   # taken_at 1790000000
    assert events[("caption_edit", "3000000000000000002")]["occurred_at_unix"] == 1790500000
    assert events[("comment", "5001")]["target_user_id"] == OWNER          # comment -> media owner
    assert events[("reply", "5009")]["target_user_id"] == COMMENTER        # reply -> parent author
    assert events[("reply", "5010")]["target_user_id"] is None             # parent not captured
    mention = events[("mention", "5009")]
    assert (mention["actor_id"], mention["target_user_id"], mention["occurred_at_unix"]) == (FAN, COMMENTER, 1790000200)
    # every event has an exact time
    assert conn.execute("SELECT COUNT(*) FROM v_events WHERE occurred_at IS NULL").fetchone()[0] == 0
