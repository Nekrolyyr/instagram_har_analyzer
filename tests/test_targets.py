import json
from urllib.parse import urlencode

from conftest import COMMENTER, FAN, OWNER, VIEWER, _entry, user, write_har

from har_analyzer import targets
from har_analyzer.filter import engine
from har_analyzer.ingest import pipeline as ingest
from har_analyzer.restructure import pipeline as restructure
from har_analyzer.common.db import connect


def build_dataset(paths):
    ingest.run(paths)
    engine.run(paths)
    restructure.run(paths)


def test_targets_ranked_without_fetched_profiles_and_viewer(project):
    build_dataset(project)
    doc = targets.build(project, limit=None)
    ids = [t["user_id"] for t in doc["targets"]]
    assert OWNER not in ids                 # profile_fetched = 1
    assert VIEWER not in ids
    assert FAN in ids and COMMENTER in ids
    scores = [t["score"] for t in doc["targets"]]
    assert scores == sorted(scores, reverse=True)
    assert doc["viewer_ids"] == [VIEWER]


def test_targets_limit_and_min_score(project):
    build_dataset(project)
    assert len(targets.build(project, limit=1)["targets"]) == 1
    assert targets.build(project, limit=None, min_score=10_000)["targets"] == []


def test_query_templates_use_captured_doc_id_and_placeholders(project):
    build_dataset(project)
    queries = targets.build(project)["queries"]
    profile = queries["profile"]
    assert profile["friendly_name"] == "PolarisProfilePageContentQuery"
    assert profile["doc_id"] == "123"                       # from the captured frame
    assert profile["variables"]["id"] == targets.USER_ID
    assert queries["posts"]["variables"]["username"] == targets.USERNAME
    # never captured in the fixture -> built-in fallback with all placeholders
    nxt = queries["posts_next"]
    assert nxt["template_from"] == "built-in fallback"
    assert nxt["variables"]["after"] == targets.AFTER


def test_run_writes_json(project):
    build_dataset(project)
    out = targets.run(project, limit=5)
    assert json.loads(out.read_text(encoding="utf-8"))["targets"]


def test_minimal_profile_har_marks_profile_fetched(project):
    """HAR format contract: an entry with only the fields the analyzer reads is enough."""
    build_dataset(project)
    body = urlencode({"fb_api_req_friendly_name": "PolarisProfilePageContentQuery", "doc_id": "123",
                      "variables": json.dumps({"id": FAN})})
    entry = _entry("POST", "https://www.instagram.com/api/graphql",
                   {"data": {"user": user(FAN, "fan_account", follower_count=9, following_count=4,
                                          media_count=2, biography="fan bio")}},
                   VIEWER, "2026-10-01T12:00:00.000Z", False, post_text=body, mime="text/javascript")
    entry["request"] = {k: v for k, v in entry["request"].items() if k != "headers"}
    entry["request"]["cookies"] = [{"name": "ds_user_id", "value": VIEWER}]
    write_har(project.source / "x_USER-collector.har", [entry])
    build_dataset(project)

    conn = connect(project.dataset_db)
    row = conn.execute("SELECT profile_fetched, follower_count, biography FROM users WHERE user_id = ?",
                       (FAN,)).fetchone()
    assert tuple(row) == (1, 9, "fan bio")
    assert FAN not in [t["user_id"] for t in targets.build(project, limit=None)["targets"]]
