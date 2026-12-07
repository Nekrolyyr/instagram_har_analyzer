"""End to end on the synthetic dataset (tests/synthetic): every offline command, every result known.

The walkthrough steps run in-process in one project; the tests below check what each stage left
behind. The expected values are derived by hand in docs/ (the same numbers appear there).
"""

import contextlib
import io
import json
import os
import sqlite3
from pathlib import Path

import pytest

from har_analyzer import cli
from synthetic import dataset as ds
from synthetic import fake_llm
from synthetic.walkthrough import STEPS

pytest.importorskip("networkx")


@pytest.fixture(scope="module")
def project(tmp_path_factory):
    root = tmp_path_factory.mktemp("synthetic")
    server, url = fake_llm.serve()
    ds.build(root, url)
    outputs, codes = {}, []
    cwd = os.getcwd()
    os.chdir(root)
    try:
        for step in STEPS:
            key = step.command                       # repeated commands: the last output
            if step.action:
                outputs[key] = step.action(root)
                codes.append(0)
                continue
            buffer = io.StringIO()
            with contextlib.redirect_stdout(buffer):
                try:
                    code = cli.main(step.args)
                except SystemExit as exc:
                    code = exc.code if isinstance(exc.code, int) else 1
            outputs[key] = buffer.getvalue()
            codes.append(code)
    finally:
        os.chdir(cwd)
        server.shutdown()
    return root, outputs, codes


def db(root: Path, name: str) -> sqlite3.Connection:
    return sqlite3.connect(root / "data" / name)


def rows(conn, sql: str) -> list:
    return [tuple(r) for r in conn.execute(sql)]


def username(user_id: str) -> str:
    return ds.NAMES[user_id]


def test_every_step_exits_as_expected(project):
    _, _, codes = project
    assert list(zip([s.command for s in STEPS], codes)) == [(s.command, s.exit_code) for s in STEPS]


# ---------------------------------------------------------------------------------------------- stage 1
def test_frames_prefilter_dedupe_and_media_index(project):
    root, _, _ = project
    conn = db(root, "01_frames.sqlite")
    files = dict(rows(conn, "SELECT file_name, entry_count FROM ingested_files"))
    assert files == {"day1.har": 23, "day2.har": 15}
    assert rows(conn, "SELECT COUNT(*) FROM frames") == [(32,)]          # 18 + 14 new
    # the likers of GSFPOST0001: captured on both days with other signatures -> one frame, two sightings
    likers = rows(conn, f"SELECT f.frame_id, COUNT(*) FROM frames f JOIN frame_sightings s USING (frame_id) "
                        f"WHERE f.path = '/api/v1/media/{ds.P1}/likers/' GROUP BY 1")
    assert len(likers) == 1 and likers[0][1] == 2
    assert rows(conn, "SELECT viewer_id, username FROM viewers") == [(ds.VIEWER, "me_viewer")]
    assert rows(conn, "SELECT COUNT(*), MIN(mime_type) FROM media_segments") == [(1, "image/jpeg")]
    # secrets never stored
    blob = " ".join(r[0] for r in conn.execute("SELECT variables FROM frames"))
    assert "SECRET" not in blob


# ---------------------------------------------------------------------------------------------- stage 2
def test_filter_decisions(project):
    root, _, _ = project
    conn = db(root, "02_filtered.sqlite")
    decisions = rows(conn, "SELECT rule_id, action, reason, COUNT(*) FROM filter_decisions GROUP BY 1, 2, 3")
    assert {(r, a, n) for r, a, _, n in decisions} == {
        ("PROFILE_INFO", "keep", 7), ("PROFILE_POSTS", "keep", 3), ("MEDIA_DETAIL", "keep", 1),
        ("COMMENTS", "keep", 4), ("COMMENTS", "drop", 1), ("LIKERS", "keep", 3), ("FOLLOWERS", "keep", 4),
        ("FOLLOWERS", "drop", 1), ("FOLLOWING", "keep", 1), ("DROP_OWN_ACTIONS", "drop", 1),
        ("DROP_VIEWER_TARGET", "drop", 1), ("DROP_VIEWER_RELATION", "drop", 1), ("DROP_ADS_PROMO", "drop", 1),
        ("HOME_FEED", "drop", 1), ("RELATED_ACCOUNTS", "drop", 1), ("UNMATCHED", "drop", 1)}
    reasons = {(r, a): why for r, a, why, _ in decisions if a == "drop"}
    assert reasons[("COMMENTS", "drop")] == "error response"
    assert reasons[("FOLLOWERS", "drop")] == "empty payload"
    assert reasons[("RELATED_ACCOUNTS", "drop")] == "rule disabled"
    assert rows(conn, "SELECT doc_id FROM doc_ids WHERE api_name = 'PolarisProfilePageContentQuery' ORDER BY 1") \
        == [("1001",), ("1002",)]


def test_inspect_lists_the_unknown_call(project):
    _, out, _ = project
    assert "1 api names without a rule" in out["har-analyzer inspect unknown --samples"]
    assert "PolarisMysteryWidgetQuery" in out["har-analyzer inspect unknown --samples"]


# ---------------------------------------------------------------------------------------------- stage 3
def test_dataset_tables(project):
    root, _, _ = project
    conn = db(root, "03_dataset.sqlite")
    counts = {t: conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in (
        "users", "username_history", "media", "comments", "follows", "likes", "media_authors", "media_tags",
        "media_resources", "mentions", "unresolved_usernames", "extract_errors", "reposts", "related_accounts")}
    assert counts == {"users": 13, "username_history": 14, "media": 3, "comments": 10, "follows": 9, "likes": 16,
                      "media_authors": 4, "media_tags": 1, "media_resources": 1, "mentions": 6,
                      "unresolved_usernames": 1, "extract_errors": 0, "reposts": 0, "related_accounts": 0}
    # the viewer, the stranger from the home feed and the suggested account never become users
    assert {username(u) for (u,) in conn.execute("SELECT user_id FROM users")} == {
        "gsf_main", "gsf_italia", "daily_news", "anna", "ben", "cara", "dan", "elio", "fede", "gina", "ugo",
        "troll", "zoe"}


def test_newest_capture_wins_and_null_does_not_erase(project):
    root, _, _ = project
    conn = db(root, "03_dataset.sqlite")
    assert rows(conn, f"SELECT follower_count, biography FROM users WHERE user_id = '{ds.GSF_MAIN}'") \
        == [(50000, "Official account. Boats to Gaza.")]
    assert rows(conn, f"SELECT like_count FROM media WHERE media_pk = '{ds.P1}'") == [(150,)]
    assert rows(conn, f"SELECT username FROM username_history WHERE user_id = '{ds.GSF_ITALIA}' ORDER BY 1") \
        == [("gsf_italia",), ("gsf_italy",)]
    assert rows(conn, "SELECT username FROM users WHERE profile_fetched = 1 ORDER BY 1") \
        == [("anna",), ("daily_news",), ("elio",), ("gsf_italia",), ("gsf_main",)]


def test_whitelist_keeps_studied_and_joint_posts(project):
    root, _, _ = project
    conn = db(root, "03_dataset.sqlite")
    assert rows(conn, "SELECT code FROM media ORDER BY 1") == [(ds.P1_CODE,), (ds.P2_CODE,), (ds.P3_CODE,)]
    assert rows(conn, f"SELECT COUNT(*) FROM comments WHERE media_pk = '{ds.P4}'") == [(0,)]
    info = dict(rows(conn, "SELECT key, value FROM build_info"))
    assert (info["media_dropped"], info["comments_dropped"], info["likes_dropped"]) == ("1", "1", "1")
    assert info["viewer_ids_excluded"] == ds.VIEWER


def test_edges(project):
    root, _, _ = project
    conn = db(root, "03_dataset.sqlite")
    follows = {(username(a), username(b)) for a, b in conn.execute("SELECT follower_id, followee_id FROM follows")}
    assert follows == {(u, "gsf_main") for u in ("anna", "ben", "cara", "dan")} \
        | {(u, "gsf_italia") for u in ("elio", "fede", "gina", "ugo")} | {("zoe", "ben")}
    likes = {(code, username(u)) for code, u in conn.execute(
        "SELECT m.code, l.user_id FROM likes l JOIN media m USING (media_pk)")}
    assert likes == {(ds.P1_CODE, u) for u in ("anna", "ben", "cara", "dan")} \
        | {(ds.P2_CODE, u) for u in ("elio", "fede", "gina", "ugo")} \
        | {(ds.P3_CODE, ds.NAMES[u]) for u in ds.HARBOUR + ds.PIAZZA}
    assert rows(conn, f"SELECT first_seen < last_seen FROM likes WHERE media_pk = '{ds.P1}'") == [(1,)] * 4
    assert rows(conn, "SELECT media_pk, user_id, role FROM media_authors ORDER BY 1, 3 DESC") == [
        (ds.P1, ds.GSF_MAIN, "owner"), (ds.P2, ds.GSF_ITALIA, "owner"),
        (ds.P3, ds.DAILY_NEWS, "owner"), (ds.P3, ds.GSF_MAIN, "coauthor")]
    assert rows(conn, "SELECT media_pk, user_id FROM media_tags") == [(ds.P1, ds.CARA)]
    assert rows(conn, "SELECT comment_pk, parent_comment_pk FROM comments WHERE parent_comment_pk IS NOT NULL") \
        == [(ds.C[4], ds.C[1])]
    assert rows(conn, f"SELECT like_count FROM comments WHERE comment_pk = '{ds.C[7]}'") == [(7,)]   # NDJSON part
    assert rows(conn, "SELECT username FROM unresolved_usernames") == [("ghost_user",)]


def test_mentions_and_events(project):
    root, _, _ = project
    conn = db(root, "03_dataset.sqlite")
    mentions = rows(conn, "SELECT source_type, source_pk, mentioned_username, mentioned_user_id IS NOT NULL, "
                          "created_at IS NOT NULL FROM mentions ORDER BY 1, 2")
    assert mentions == [("caption", ds.P1, "gsf_italia", 1, 1), ("caption", ds.P2, "foreign_ministry", 0, 0),
                        ("comment", ds.C[4], "anna", 1, 1), ("comment", ds.C[6], "foreign_ministry", 0, 1),
                        ("comment", ds.C[8], "foreign_ministry", 0, 1), ("comment", ds.C[9], "gina", 1, 0)]
    assert dict(rows(conn, "SELECT event_type, COUNT(*) FROM v_events GROUP BY 1")) == {
        "post": 2, "reel": 1, "caption_edit": 1, "comment": 9, "reply": 1, "mention": 4}
    assert rows(conn, f"SELECT expected, collected FROM v_coverage WHERE entity_id = '{ds.GSF_MAIN}' "
                      f"AND relation = 'followers'") == [(50000, 4)]


# ---------------------------------------------------------------------------------------------- analyses
def test_comment_scores(project):
    root, _, _ = project
    conn = db(root, "04_analysis.sqlite")
    scores = dict(rows(conn, "SELECT comment_pk, sentiment FROM v_comment_scores"))
    assert scores == {ds.C[1]: 5, ds.C[2]: 5, ds.C[3]: -5, ds.C[4]: 5, ds.C[5]: 5, ds.C[6]: 3, ds.C[7]: 5,
                      ds.C[8]: 5, ds.C[9]: 5, ds.C[11]: -5}
    raw = json.loads(conn.execute(f"SELECT raw_output FROM comment_ratings WHERE comment_pk = '{ds.C[8]}' "
                                  f"AND dimension = 'sentiment'").fetchone()[0])
    assert (raw["base"], raw["target"], raw["sign"]) == (-5.0, "politicians", -1.0)        # the flip
    rules = dict(rows(conn, "SELECT comment_pk, json_extract(raw_output, '$.rule') FROM comment_ratings "
                            "WHERE dimension = 'sentiment' AND raw_output LIKE '%rule%'"))
    assert rules == {ds.C[1]: "positive", ds.C[2]: "positive", ds.C[3]: "hostile", ds.C[4]: "positive",
                     ds.C[5]: "positive", ds.C[6]: "tag_official", ds.C[9]: "positive", ds.C[11]: "hostile"}
    relevance = rows(conn, "SELECT status, COUNT(*), MAX(score) FROM comment_ratings "
                           "WHERE dimension = 'relevance' GROUP BY 1 ORDER BY 1")
    assert relevance == [("ok", 2, 4.0), ("skipped", 8, None)]


def test_agreement_with_hand_labels(project):
    _, out, _ = project
    text = out["har-analyzer analyze report --agreement data/label_sample.csv"]
    assert "sentiment: n=2  MAE=0.00  exact=100%" in text
    assert "relevance: n=2  MAE=1.00  exact=50%  same class=100%" in text


def test_communities(project):
    root, out, _ = project
    sweep = out["har-analyzer analyze communities --threshold 0.3,0.5,0.7,0.9"]
    assert "0.70        12            2" in sweep and "0.90         7            1" in sweep
    conn = db(root, "04_analysis.sqlite")
    run = conn.execute("SELECT MAX(run_id) FROM analysis_runs WHERE kind = 'communities'").fetchone()[0]
    members = {}
    for user_id, cid, via in conn.execute("SELECT user_id, community_id, absorbed_via FROM community_membership "
                                          "WHERE run_id = ?", (run,)):
        members.setdefault(cid, set()).add((username(user_id), via and username(via)))
    assert members == {1: {("anna", None), ("ben", None), ("cara", None), ("dan", None), ("zoe", "ben")},
                       2: {("elio", None), ("fede", None), ("gina", None), ("ugo", None)},
                       None: {("gsf_main", None), ("gsf_italia", None), ("troll", None)}}
    cosine = {frozenset((username(a), username(b))): round(c, 3) for a, b, c in conn.execute(
        "SELECT user_a, user_b, cosine FROM similarity_edges WHERE run_id = ?", (run,))}
    assert len(cosine) == 12 and min(cosine.values()) == cosine[frozenset(("ben", "cara"))] == 0.719
    assert cosine[frozenset(("anna", "dan"))] == 0.956
    summary = rows(conn, f"SELECT community_id, size, n_absorbed, mean_sentiment FROM community_summary "
                         f"WHERE run_id = {run} ORDER BY 1")
    assert summary == [(1, 4, 1, 5.0), (2, 4, 0, 4.6)]
    assert rows(conn, f"SELECT community_id, name FROM community_names WHERE run_id = {run} ORDER BY 1") \
        == [(1, "Genoa Sailing Club"), (2, "Palermo Choir")]
    # connected components without leaves: the same groups, zoe stays out
    components = conn.execute("SELECT MIN(run_id) FROM analysis_runs WHERE kind = 'communities'").fetchone()[0]
    assert rows(conn, f"SELECT COUNT(*) FROM community_membership WHERE run_id = {components} "
                      f"AND absorbed_via IS NOT NULL") == [(0,)]


def test_activation(project):
    root, _, _ = project
    conn = db(root, "04_analysis.sqlite")

    def metrics(definition):
        return [dict(rows(conn, f"SELECT metric, value FROM activation_results WHERE run_id = {r} AND seed = '*'"))
                for (r,) in conn.execute("SELECT DISTINCT run_id FROM activation_seeds WHERE seed_definition = ? "
                                         "ORDER BY run_id", (definition,))]

    day1, both = metrics("owner:gsf_main")
    assert (day1["posts"], day1["primary"], day1["owner_audience"], day1["secondary_observed"],
            day1["activation_users"]) == (1, 5, 4, 1, 6)
    assert (both["posts"], both["authors"], both["primary"], both["primary_outside_audience"],
            both["activation_users"]) == (2, 2, 9, 5, 10)
    (one,) = metrics(f"media:{ds.P1}")
    assert (one["primary"], one["primary_in_audience"], one["primary_outside_audience"], one["secondary_observed"],
            one["secondary_new_audience"]) == (5, 4, 1, 1, 1)
    run = conn.execute(f"SELECT run_id FROM activation_seeds WHERE seed_definition = 'media:{ds.P1}'").fetchone()[0]
    levels = {(username(u), level) for u, level in conn.execute(
        f"SELECT user_id, level FROM activation_users WHERE run_id = {run}")}
    assert levels == {(u, 0) for u in ("anna", "ben", "cara", "dan")} \
        | {(u, 1) for u in ("anna", "ben", "cara", "dan", "troll")} | {("zoe", 2)}


def test_comment_graph(project):
    root, _, _ = project
    text = (root / "data/export/comment_graph/comment_graph.graphml").read_text(encoding="utf-8")
    assert text.count('<data key="e_relation">comment</data>') == 10
    aggregated = (root / "data/export/comment_graph/comment_graph_aggregated_pseudonymized.graphml").read_text(
        encoding="utf-8")
    assert aggregated.count('<data key="e_relation">comment</data>') == 9 and "anna" not in aggregated


# ---------------------------------------------------------------------------------------------- exports
def test_table_exports(project):
    root, _, _ = project
    assert len(list((root / "data/export/csv").glob("*.csv"))) == 14
    assert len(list((root / "data/export/parquet").glob("*.parquet"))) == 14
    pseudo = root / "data/export/csv_pseudo"
    assert len(list(pseudo.glob("*.csv"))) == 11                     # the views with id lists are left out
    users = (pseudo / "users.csv").read_text(encoding="utf-8")
    assert "gsf_main" not in users and "biography" not in users.splitlines()[0]
    graph = (root / "data/export/graphml/instagram.graphml").read_text(encoding="utf-8")
    assert graph.count("<node ") == 16 and graph.count("<edge ") == 39


def test_media_from_har(project):
    root, _, _ = project
    assert (root / "data/media/gsf_main/2026-09-01_GSFPOST0001.jpg").read_bytes() \
        == __import__("base64").b64decode(ds.JPEG_B64)
    report = (root / "data/media/downloads.csv").read_text(encoding="utf-8")
    assert report.count(",missing,") == 2 and report.count(",har,") == 1


def test_viewer_bundle(project):
    root, _, _ = project
    conn = sqlite3.connect(root / "data/export/viewer/network.netview")
    meta = dict(rows(conn, "SELECT key, value FROM meta"))
    assert (meta["node_count"], meta["edge_count"], meta["absorbed_total"]) == ("12", "22", "1")
    named = rows(conn, "SELECT username FROM nodes WHERE username NOT LIKE 'u\\_%' ESCAPE '\\' ORDER BY 1")
    assert named == [("gsf_italia",), ("gsf_main",)]                  # everyone else has < 10 000 followers
    assert rows(conn, "SELECT name, size, size_with_absorbed, is_source FROM communities ORDER BY id") == [
        ("Genoa Sailing Club", 4, 5, 0), ("Palermo Choir", 4, 4, 0), (None, 2, 2, 1)]
    assert rows(conn, "SELECT code FROM media ORDER BY media_pk") == [(ds.P1_CODE,), (ds.P2_CODE,), (None,)]
    assert rows(conn, "SELECT media_pk, file FROM media_files") == [(ds.P1, f"{ds.P1}_0.jpg")]
    assert (root / "data/export/viewer/media" / f"{ds.P1}_0.jpg").exists()
    assert rows(conn, "SELECT src, dst, n FROM community_sentiment") == [(1, 2, 5)]
