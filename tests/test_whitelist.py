import sqlite3

from conftest import COAUTHOR, COMMENTER, FAN, MEDIA_PK, OWNER, graphql_entry, media, rest_entry, user, \
    write_har

from har_analyzer.filter import engine
from har_analyzer.ingest import pipeline as ingest
from har_analyzer.restructure import pipeline as restructure
from har_analyzer.restructure import whitelist

OTHER = "100000000009"
OTHER_MEDIA = "3000000000000000009"


def build(project, text=None, enabled=True):
    write_har(project.source / "other.har", [
        graphql_entry("PolarisProfilePostsQuery", {"username": "other_account"},
                      {"data": {"xdt_api__v1__feed__user_timeline_graphql_connection": {
                          "edges": [{"node": media(pk=OTHER_MEDIA, owner=OTHER, code="OtHeRcOdE01",
                                                   user=user(OTHER, "other_account"), top_likers=[])}],
                          "page_info": {"has_next_page": False}}}}),
        rest_entry(f"/api/v1/media/{OTHER_MEDIA}/likers/",
                   {"users": [user(FAN, "fan_account")], "user_count": 1, "status": "ok"}),
    ])
    if text is not None:
        project.whitelist.write_text(text, encoding="utf-8")
    ingest.run(project)
    engine.run(project)
    restructure.run(project, whitelist=enabled)
    conn = sqlite3.connect(project.dataset_db)
    conn.row_factory = sqlite3.Row
    return conn


def media_pks(conn):
    return {r[0] for r in conn.execute("SELECT media_pk FROM media")}


def test_no_file_keeps_everything(project):
    conn = build(project)
    assert {MEDIA_PK, OTHER_MEDIA} <= media_pks(conn)
    assert dict(conn.execute("SELECT key, value FROM build_info").fetchall())["whitelist"] == "none"


def test_whitelist_drops_other_accounts_and_their_edges(project):
    conn = build(project, "# official\n@Owner_Account   # main account\n")
    assert OTHER_MEDIA not in media_pks(conn) and MEDIA_PK in media_pks(conn)
    assert conn.execute("SELECT COUNT(*) FROM likes WHERE media_pk = ?", (OTHER_MEDIA,)).fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM likes WHERE media_pk = ?", (MEDIA_PK,)).fetchone()[0] > 0
    assert conn.execute("SELECT user_id FROM comments WHERE media_pk = ?", (MEDIA_PK,)).fetchone()[0] == COMMENTER
    # users and follows are not tied to posts
    assert conn.execute("SELECT 1 FROM users WHERE user_id = ?", (OTHER,)).fetchone()
    assert conn.execute("SELECT COUNT(*) FROM follows WHERE followee_id = ?", (OWNER,)).fetchone()[0] > 0
    info = dict(conn.execute("SELECT key, value FROM build_info").fetchall())
    assert info["whitelist_accounts"] == "1" and int(info["media_dropped"]) >= 1
    assert len(info["whitelist_sha256"]) == 64


def test_coauthor_keeps_collaboration_post(project):
    conn = build(project, "coauthor_account\n")
    assert media_pks(conn) == {MEDIA_PK}                  # co-authored; the owner's other post is dropped


def test_disabled_ignores_file(project):
    conn = build(project, "coauthor_account\n", enabled=False)
    assert {MEDIA_PK, OTHER_MEDIA} <= media_pks(conn)
    assert dict(conn.execute("SELECT key, value FROM build_info").fetchall())["whitelist"] == "disabled"


def test_resolve_uses_username_history():
    conn = sqlite3.connect(":memory:")
    conn.executescript("""CREATE TABLE users (user_id TEXT, username TEXT);
                          CREATE TABLE username_history (user_id TEXT, username TEXT);
                          INSERT INTO users VALUES ('1', 'new_name');
                          INSERT INTO username_history VALUES ('1', 'old_name');""")
    assert whitelist.resolve(conn, ["old_name", "missing"]) == ({"1"}, ["missing"])


def test_suggest_lists_gsf_named_accounts(project):
    conn = build(project)
    conn.execute("UPDATE users SET username = 'spain_globalsumud' WHERE user_id = ?", (COAUTHOR,))
    lines = whitelist.suggest(conn, ["spain_globalsumud"])
    entries = [line for line in lines if not line.startswith("#")]
    assert len(entries) == 1 and entries[0].startswith("spain_globalsumud") and "already listed" in entries[0]
