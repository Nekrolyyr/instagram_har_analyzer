import sqlite3

import pytest
from conftest import VIEWER, graphql_entry, rest_entry

from har_analyzer.filter import engine
from har_analyzer.filter.engine import UNMATCHED, decide
from har_analyzer.filter.report import unknown_calls
from har_analyzer.filter.rules import ALL_RULES, RULES_BY_ID
from har_analyzer.ingest import pipeline
from har_analyzer.ingest.pipeline import entry_to_frames

USER = {"pk": "1", "username": "a"}


def frame_of(entry):
    return next(entry_to_frames(entry, 0, "t.har", VIEWER))


def gql(name, response=None, variables=None):
    return frame_of(graphql_entry(name, variables or {"id": "1"}, response or {"data": {"user": USER}}))


def rest(path, response=None):
    return frame_of(rest_entry(path, response or {"users": [USER]}))


@pytest.mark.parametrize("frame_factory, rule_id", [
    (lambda: gql("PolarisProfilePageContentQuery"), "PROFILE_INFO"),
    (lambda: gql("PolarisUserHoverCardContentV2Query"), "PROFILE_INFO"),
    (lambda: rest("/api/v1/friendships/5/followers/"), "FOLLOWERS"),
    (lambda: rest("/api/v1/friendships/5/following/"), "FOLLOWING"),
    (lambda: gql("PolarisProfilePostsQuery"), "PROFILE_POSTS"),
    (lambda: gql("PolarisProfilePostsTabContentQuery_connection"), "PROFILE_POSTS"),
    (lambda: gql("PolarisProfileReelsTabContentQuery_connection"), "PROFILE_REELS"),
    (lambda: gql("PolarisProfileRepostsTabContentQuery"), "PROFILE_REPOSTS"),
    (lambda: gql("PolarisPostRootQuery"), "MEDIA_DETAIL"),
    (lambda: rest("/api/v1/media/5/info/"), "MEDIA_DETAIL"),
    (lambda: gql("PolarisPostCommentsPaginationQuery"), "COMMENTS"),
    (lambda: rest("/api/v1/media/5/comments/"), "COMMENTS"),
    (lambda: rest("/api/v1/media/5/comments/6/child_comments/"), "COMMENTS"),
    (lambda: rest("/api/v1/media/5/likers/"), "LIKERS"),
    (lambda: gql("PolarisFollowListContentWrapperQuery"), "PROFILE_INFO"),
    (lambda: gql("PolarisPostChildCommentsQuery"), "COMMENTS"),
])
def test_keep_rules(frame_factory, rule_id):
    decision = decide(frame_factory())
    assert (decision.rule_id, decision.action) == (rule_id, "keep")


@pytest.mark.parametrize("frame_factory, rule_id", [
    (lambda: gql("PolarisStoriesV3SeenMutation"), "DROP_OWN_ACTIONS"),
    (lambda: gql("PolarisProfilePageContentQuery", variables={"id": VIEWER}), "DROP_VIEWER_TARGET"),
    (lambda: rest("/api/v1/friendships/show_many/"), "DROP_VIEWER_RELATION"),
    (lambda: gql("IGDBadgeCountOffMsysQuery"), "DROP_DIRECT"),
    (lambda: gql("QuickPromotionSupportIGSchemaBatchFetchQuery"), "DROP_ADS_PROMO"),
    (lambda: gql("PolarisClipsAdsPoolQuery"), "DROP_ADS_PROMO"),
    (lambda: gql("PolarisAPIGetFrCookieQuery"), "DROP_SESSION"),
    (lambda: gql("PolarisCaaFetaSavePasswordModalGatedIsFetaQuery"), "DROP_SESSION"),
    (lambda: gql("PolarisProfileNoteBubbleQuery"), "DROP_UI_NOISE"),
    (lambda: gql("PolarisThreadsNavItemWithBadgeQuery"), "DROP_UI_NOISE"),
    (lambda: rest("/api/v1/web/get_profile_pic_props/some.user/"), "DROP_UI_NOISE"),
    (lambda: gql("PolarisStoriesV3AdsPoolQuery"), "DROP_ADS_PROMO"),
    (lambda: gql("PolarisStoriesV3ReelPageStandaloneQuery"), "STORIES"),   # disabled -> drop
    (lambda: gql("PolarisStoriesV3ReelPageGalleryPaginationQuery"), "STORIES"),
    (lambda: gql("PolarisClipsHomeRootQuery"), "REELS_FEED"),
    (lambda: gql("PolarisFeedTimelineRootV2Query"), "HOME_FEED"),
    (lambda: gql("PolarisProfileSuggestedUsersWithPreloadableQuery"), "RELATED_ACCOUNTS"),   # disabled -> drop
    (lambda: gql("PolarisProfileSuggestedUsersWithLazyQueryQuery"), "RELATED_ACCOUNTS"),
    (lambda: gql("SomethingBrandNewQuery"), UNMATCHED),
])
def test_drop_rules(frame_factory, rule_id):
    decision = decide(frame_factory())
    assert (decision.rule_id, decision.action) == (rule_id, "drop")


def test_quality_gate_drops_empty_and_errors():
    empty = gql("PolarisProfilePostsQuery", {"data": {"conn": {"edges": []}, "xdt_viewer": {"user": {"pk": VIEWER}}}})
    assert decide(empty).reason == "empty payload"
    error = gql("PolarisProfilePostsQuery", {"errors": [{"message": "x"}]})
    assert decide(error).reason == "error response"


def test_rule_ids_unique_and_labelled():
    assert len(RULES_BY_ID) == len(ALL_RULES)
    assert all(r.label for r in ALL_RULES)


def test_doc_id_drift_is_logged(project, caplog):
    import json
    from urllib.parse import urlencode

    from conftest import write_har

    entries = [graphql_entry("PolarisProfilePageContentQuery", {"id": "1"}, {"data": {"user": USER}}),
               graphql_entry("PolarisProfilePageContentQuery", {"id": "2"}, {"data": {"user": {**USER, "pk": "2"}}},
                             ts="2026-09-30T00:00:00.000Z")]
    entries[1]["request"]["postData"]["text"] = urlencode({
        "fb_api_req_friendly_name": "PolarisProfilePageContentQuery", "doc_id": "999",
        "variables": json.dumps({"id": "2"})})
    write_har(project.source / "session1.har", entries)
    pipeline.run(project)
    with caplog.at_level("WARNING"):
        engine.run(project)
    assert "doc_id drift: PolarisProfilePageContentQuery now uses doc_id 999" in caplog.text


def test_engine_incremental(project):
    pipeline.run(project)
    first = engine.run(project)
    assert first["keep"] > 0
    again = engine.run(project)
    assert again["keep"] == 0 and again["already_filtered"] == first["keep"] + first["drop"]
    conn = sqlite3.connect(project.filtered_db)
    kept = {r[0] for r in conn.execute("SELECT rule_id FROM filtered_frames")}
    assert kept == {"PROFILE_INFO", "PROFILE_POSTS", "COMMENTS", "LIKERS", "FOLLOWERS", "FOLLOWING",
                    "MEDIA_DETAIL"}
    assert unknown_calls(project) == {}
