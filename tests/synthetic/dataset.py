"""The synthetic dataset: two small HAR captures with a known outcome for every pipeline stage.

Everything here is invented: ids, names, texts and the one image. The story:

    Two campaign accounts are studied (post_whitelist.txt): @gsf_main and @gsf_italia (which was
    called @gsf_italy in the first capture). Four fans of @gsf_main (anna, ben, cara, dan – the
    "harbour" group) and four fans of @gsf_italia (elio, fede, gina, ugo – the "piazza" group)
    like and comment. A troll insults both accounts, zoe only follows ben, and @daily_news is a
    news account that is *not* studied: its solo post is dropped, its joint post with @gsf_main
    is kept. Every fan liked that joint post, so liking it says nothing about who belongs together.

Two captures by the logged-in account @me_viewer:

    day1.har  2026-09-03  gsf_main, its post GSFPOST0001, likers, comments, follower lists
    day2.har  2026-09-05  gsf_italia, its reel GSFREEL0002, daily_news and its two posts,
                          a newer capture of GSFPOST0001

Each entry exists for one behaviour (see the ``# ->`` comments). The expected results are stated
in tests/test_synthetic.py and walked through in docs/.
"""

import base64
import json
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlencode

# ---------------------------------------------------------------------------------------------- ids
VIEWER = "900000000001"            # me_viewer: the logged-in account; excluded everywhere
GSF_MAIN = "100000000001"          # studied, 50 000 followers
GSF_ITALIA = "100000000002"        # studied, renamed gsf_italy -> gsf_italia, 12 000 followers
DAILY_NEWS = "100000000003"        # not studied, 9 000 followers
ANNA, BEN, CARA, DAN = "200000000001", "200000000002", "200000000003", "200000000004"     # harbour
ELIO, FEDE, GINA, UGO = "200000000011", "200000000012", "200000000013", "200000000014"   # piazza
TROLL = "200000000021"
ZOE = "200000000031"               # follows ben only: a leaf of the user graph
STRANGER = "300000000001"          # only in the home feed (dropped)
SUGGESTED = "300000000002"         # only in "suggested accounts" (rule disabled)

NAMES = {VIEWER: "me_viewer", GSF_MAIN: "gsf_main", GSF_ITALIA: "gsf_italia", DAILY_NEWS: "daily_news",
         ANNA: "anna", BEN: "ben", CARA: "cara", DAN: "dan", ELIO: "elio", FEDE: "fede", GINA: "gina",
         UGO: "ugo", TROLL: "troll", ZOE: "zoe", STRANGER: "stranger", SUGGESTED: "suggested"}
HARBOUR = (ANNA, BEN, CARA, DAN)
PIAZZA = (ELIO, FEDE, GINA, UGO)

P1, P1_CODE = "3000000000000000001", "GSFPOST0001"   # gsf_main, post
P2, P2_CODE = "3000000000000000002", "GSFREEL0002"   # gsf_italia, reel, edited caption
P3, P3_CODE = "3000000000000000003", "NEWSCOLLAB3"   # daily_news with co-author gsf_main: kept
P4, P4_CODE = "3000000000000000004", "NEWSSOLO004"   # daily_news alone: dropped by the whitelist
P9, P9_CODE = "3000000000000000009", "STRANGER009"   # a stranger's post in the home feed

# comments: P1 c1-c4 (+ the viewer's own), P2 c5-c9 and c11, P4 c10
C = {i: f"1800000000000000{i:02d}" for i in range(1, 13)}

WHITELIST = """# Studied accounts (synthetic dataset). gsf_italy is the old name of gsf_italia.
gsf_main
gsf_italy
"""

# A 48x48 JPEG (a boat), the only media body in the captures.
JPEG_B64 = (
    "/9j/4AAQSkZJRgABAQAAAQABAAD/2wBDAAoHBwgHBgoICAgLCgoLDhgQDg0NDh0VFhEYIx8lJCIfIiEmKzcvJik0KSEiMEExNDk7Pj4+"
    "JS5ESUM8SDc9Pjv/2wBDAQoLCw4NDhwQEBw7KCIoOzs7Ozs7Ozs7Ozs7Ozs7Ozs7Ozs7Ozs7Ozs7Ozs7Ozs7Ozs7Ozs7Ozs7Ozs7Ozs7"
    "Ozv/wAARCAAwADADASIAAhEBAxEB/8QAHwAAAQUBAQEBAQEAAAAAAAAAAAECAwQFBgcICQoL/8QAtRAAAgEDAwIEAwUFBAQAAAF9AQID"
    "AAQRBRIhMUEGE1FhByJxFDKBkaEII0KxwRVS0fAkM2JyggkKFhcYGRolJicoKSo0NTY3ODk6Q0RFRkdISUpTVFVWV1hZWmNkZWZnaGlq"
    "c3R1dnd4eXqDhIWGh4iJipKTlJWWl5iZmqKjpKWmp6ipqrKztLW2t7i5usLDxMXGx8jJytLT1NXW19jZ2uHi4+Tl5ufo6erx8vP09fb3"
    "+Pn6/8QAHwEAAwEBAQEBAQEBAQAAAAAAAAECAwQFBgcICQoL/8QAtREAAgECBAQDBAcFBAQAAQJ3AAECAxEEBSExBhJBUQdhcRMiMoEI"
    "FEKRobHBCSMzUvAVYnLRChYkNOEl8RcYGRomJygpKjU2Nzg5OkNERUZHSElKU1RVVldYWVpjZGVmZ2hpanN0dXZ3eHl6goOEhYaHiImK"
    "kpOUlZaXmJmaoqOkpaanqKmqsrO0tba3uLm6wsPExcbHyMnK0tPU1dbX2Nna4uPk5ebn6Onq8vP09fb3+Pn6/9oADAMBAAIRAxEAPwDn"
    "KKKK+iPBCiiuq8e6dLHq8mpA7o52CMSRlWAwBj02qPyPtWFTEQp1IU5favb5GsaUpQlNdDlaKKK3MgooooAK9a1O1ivVuraYZSUsp6ZH"
    "PUZ7jrXktesX2oWVtfTRT3kEUgc5R5VUjPI4J9K+X4jVRxpOmndN7fI9nKnG81LbT9Ty69s5tPvJLWcASRnB2nIPcH8qgrsvFSabqNmL"
    "mC+tmuYBwqyoTIvcdc8dR+PHNcbXs5fi3iqCnJWls15/5P8A4BwYqiqNRxTuugV6N4Z0Twtr+lLcf2dGtynyzxLcS/I3Y8t0PUflk4Ne"
    "c1f0XWrvQb/7ZZ+WXKFGWRcqynse/UA8HtXTWhKcfddmZUpxjL3ldHp3/CDeG/8AoG/+R5P/AIqrF94U0TUryS8vLLzZ5Mbm81xnAAHA"
    "OOgFcT/wsvWf+fWx/wC/b/8AxVH/AAsvWf8An1sf+/b/APxVcXsMRe9/xO321Da34HQ6x4b8J6Npkt7caeuEB2IbiQeY+OFHPf8ATk9q"
    "8xkYPIzqixhiSEXOF9hkk/ma09e8R33iGSF7wRIIQQiRKQBnqeST2HftWVXZQpyhH33dnJWnGT91WR//2Q=="
)


def ts(text: str) -> int:
    """'2026-09-01 08:00' (UTC) -> unix seconds."""
    return int(datetime.strptime(text, "%Y-%m-%d %H:%M").replace(tzinfo=timezone.utc).timestamp())


T_P1, T_P2, T_P3, T_P4 = ts("2026-09-01 08:00"), ts("2026-09-02 18:00"), ts("2026-09-02 08:00"), ts("2026-09-01 12:00")
T_P2_EDIT = ts("2026-09-02 19:15")


# ---------------------------------------------------------------------------------------------- objects
def cdn(path: str, sig: str, stp: str = "dst-jpg_e35") -> str:
    """A signed CDN URL. Only ``oh``/``oe`` change between fetches; ingest strips them before hashing."""
    return f"https://scontent-fra5-1.cdninstagram.com/v/t51.2885-15/{path}?stp={stp}&_nc_ht=x&oh={sig}&oe=6A000000"


def user(pk: str, sig: str = "A", **extra) -> dict:
    """A user as it appears inside lists: id, name, signed profile picture. No counts."""
    return {"pk": pk, "id": pk, "username": NAMES[pk], "full_name": NAMES[pk].title(),
            "profile_pic_url": cdn(f"{NAMES[pk]}_pic.jpg", sig, "s150x150"), **extra}


def profile(pk: str, **extra) -> dict:
    """A full profile header (has follower_count -> profile_fetched = 1)."""
    return {"pk": pk, "id": pk, "username": NAMES[pk], "is_private": False, **extra}


def media(pk, code, owner, taken_at, caption, **extra) -> dict:
    base = {"__typename": "XDTMediaDict", "pk": pk, "id": f"{pk}_{owner}", "code": code,
            "taken_at": taken_at, "media_type": 1, "product_type": "feed",
            "user": {"pk": owner, "id": owner, "username": NAMES[owner]},
            "caption": {"pk": pk + "0", "text": caption, "created_at": taken_at},
            "coauthor_producers": [], "top_likers": []}
    base.update(extra)
    return base


def comment(i: int, owner: str, text: str, created: str, **extra) -> dict:
    return {"__typename": "XDTCommentDict", "pk": C[i], "text": text, "created_at": ts(created),
            "comment_like_count": 0, "child_comment_count": 0, "parent_comment_id": None,
            "user": {"pk": owner, "id": owner, "username": NAMES[owner]}, **extra}


# ---------------------------------------------------------------------------------------------- HAR entries
class Capture:
    """Builds one HAR file. Entries are timed one second apart from ``start``."""

    def __init__(self, start: str):
        self.start = datetime.strptime(start, "%Y-%m-%d %H:%M").replace(tzinfo=timezone.utc).timestamp()
        self.entries: list[dict] = []

    def _time(self) -> str:
        t = datetime.fromtimestamp(self.start + len(self.entries), timezone.utc)
        return t.strftime("%Y-%m-%dT%H:%M:%S.000Z")

    def raw(self, method: str, url: str, text: str, mime: str, status: int = 200, b64: bool = False,
            post: str | None = None) -> None:
        content = {"mimeType": mime, "size": len(text), "text": text}
        if b64:
            content.update(encoding="base64")
        request = {"method": method, "url": url,
                   "headers": [{"name": "X-CSRFToken", "value": "SECRET-csrf"}],
                   "cookies": [{"name": "ds_user_id", "value": VIEWER}, {"name": "sessionid", "value": "SECRET"}]}
        if post is not None:
            request["postData"] = {"mimeType": "application/x-www-form-urlencoded", "text": post}
        self.entries.append({"startedDateTime": self._time(), "request": request,
                             "response": {"status": status, "headers": [], "content": content}})

    def graphql(self, name: str, variables: dict, response, doc_id: str = "9000", status: int = 200,
                b64: bool = False, ndjson: list | None = None) -> None:
        post = urlencode({"fb_api_req_friendly_name": name, "doc_id": doc_id, "variables": json.dumps(variables),
                          "fb_dtsg": "SECRET-token", "__req": str(len(self.entries))})
        text = "\n".join(json.dumps(x, ensure_ascii=False) for x in [response, *(ndjson or [])])
        if b64:
            text = base64.b64encode(text.encode()).decode()
        self.raw("POST", "https://www.instagram.com/graphql/query", text, "text/javascript", status, b64, post)

    def rest(self, path: str, response, method: str = "GET", prefix: str = "") -> None:
        self.raw(method, "https://www.instagram.com" + path, prefix + json.dumps(response, ensure_ascii=False),
                 "application/json")

    def html(self, path: str, root: str, value) -> None:
        payload = json.dumps({"require": [["ScheduledServerJS", "handle", None,
                                           [{"__bbox": {"result": {"data": {root: value}}}}]]]})
        page = f'<html><body><script type="application/json" data-sjs>{payload}</script></body></html>'
        self.raw("GET", "https://www.instagram.com" + path, page, "text/html")

    def write(self, path: Path) -> Path:
        path.parent.mkdir(parents=True, exist_ok=True)
        log = {"log": {"version": "1.2", "creator": {"name": "synthetic", "version": "1"}, "entries": self.entries}}
        path.write_text(json.dumps(log, ensure_ascii=False, indent=1), encoding="utf-8")
        return path


def viewer_block() -> dict:
    return {"user": {"id": VIEWER, "pk": VIEWER, "username": "me_viewer"}}


def day1() -> Capture:
    cap = Capture("2026-09-03 09:00")
    # -> prefilter: an image without a body (mime), a script (host), a logging call (path)
    cap.raw("GET", cdn("other.jpg", "X"), "", "image/jpeg")
    cap.raw("GET", "https://static.cdninstagram.com/rsrc.php/v3/app.js", "var x = 1;", "application/x-javascript")
    cap.raw("POST", "https://www.instagram.com/ajax/bz", '{"ok":1}', "application/json", post="q=1")
    # -> media converter: the image of GSFPOST0001 with its body (indexed in media_segments)
    cap.raw("GET", cdn("p1.jpg", "IMG1"), JPEG_B64, "image/jpeg", b64=True)

    # -> PROFILE_INFO; doc_id 1001 (day 2 uses 1002: doc_id drift warning); viewer block names the viewer
    cap.graphql("PolarisProfilePageContentQuery", {"id": GSF_MAIN, "render_surface": "PROFILE"},
                {"data": {"user": profile(GSF_MAIN, full_name="Global Sumud Flotilla", is_verified=True,
                                          follower_count=49000, following_count=12, media_count=40,
                                          biography="Official account. Boats to Gaza."),
                          "viewer": viewer_block()}}, doc_id="1001")
    # -> PROFILE_INFO under the OLD username gsf_italy (username_history keeps both names)
    cap.graphql("PolarisProfilePageContentQuery", {"id": GSF_ITALIA},
                {"data": {"user": profile(GSF_ITALIA, username="gsf_italy", full_name="Global Sumud Flotilla Italia",
                                          follower_count=11500, following_count=40, media_count=12,
                                          biography="Delegazione italiana")}}, doc_id="1001")
    # -> DROP_VIEWER_TARGET: the viewer's own profile
    cap.graphql("PolarisProfilePageContentQuery", {"id": VIEWER},
                {"data": {"user": profile(VIEWER, full_name="Me", follower_count=10)}}, doc_id="1001")
    # -> PROFILE_INFO (hover card): anna gets a full profile with a biography (used to name communities)
    cap.graphql("PolarisUserHoverCardContentV2Query", {"userID": ANNA},
                {"data": {"user": profile(ANNA, full_name="Anna", follower_count=120, following_count=80,
                                          biography="Sailing club Genoa")}})

    # -> PROFILE_POSTS, base64-encoded body. GSFPOST0001: image, tag (cara), caption mention, e-mail
    p1 = media(P1, P1_CODE, GSF_MAIN, T_P1,
               "Day 1: we set sail! Follow @gsf_italia. Press: press@gsf.example",
               like_count=120, comment_count=5,
               image_versions2={"candidates": [{"url": cdn("p1.jpg", "IMG0"), "width": 48, "height": 48}]},
               usertags={"in": [{"user": {"pk": CARA, "username": "cara"}, "position": [0.5, 0.5]}]})
    cap.graphql("PolarisProfilePostsQuery", {"username": "gsf_main", "data": {"count": 12}},
                {"data": {"xdt_api__v1__feed__user_timeline_graphql_connection": {
                    "edges": [{"node": p1}], "page_info": {"has_next_page": False}}}}, b64=True)

    # -> COMMENTS: three top-level comments; the viewer's own comment is excluded
    cap.graphql("PolarisPostCommentsContainerQuery", {"media_id": P1},
                {"data": {"xdt_api__v1__media__media_id__comments__connection": {"edges": [
                    {"node": comment(1, ANNA, "❤️❤️", "2026-09-01 09:00", child_comment_count=1)},
                    {"node": comment(2, BEN, "👏🙏 @me_viewer", "2026-09-01 09:30")},
                    {"node": comment(3, TROLL, "🤡🤡", "2026-09-01 10:00")},
                    {"node": comment(12, VIEWER, "nice trip", "2026-09-01 10:30")},
                ], "page_info": {"has_next_page": False}}}})
    # -> COMMENTS (child comments, REST): the parent comment comes from the URL
    cap.rest(f"/api/v1/media/{P1}/comments/{C[1]}/child_comments/",
             {"child_comments": [comment(4, DAN, "@anna 🙏", "2026-09-01 11:00")], "status": "ok"})
    # -> LIKERS; the viewer's like is excluded. Captured again on day 2 with other signatures: one frame
    cap.rest(f"/api/v1/media/{P1}/likers/",
             {"users": [user(u, "D1") for u in (ANNA, BEN, CARA, DAN, VIEWER)], "user_count": 5, "status": "ok",
              "extensions": {"is_final": True}})

    # -> FOLLOWERS in two pages (cursor = max_id); the viewer is excluded
    cap.rest(f"/api/v1/friendships/{GSF_MAIN}/followers/?count=12",
             {"users": [user(ANNA), user(BEN)], "next_max_id": "12", "has_more": True, "status": "ok"})
    cap.rest(f"/api/v1/friendships/{GSF_MAIN}/followers/?count=12&max_id=12",
             {"users": [user(CARA), user(DAN), user(VIEWER)], "has_more": False, "status": "ok"})
    # -> FOLLOWING: anna -> gsf_main again (same edge from the other side: stored once)
    cap.rest(f"/api/v1/friendships/{ANNA}/following/?count=12", {"users": [user(GSF_MAIN)], "status": "ok"})
    # -> FOLLOWERS: zoe follows ben
    cap.rest(f"/api/v1/friendships/{BEN}/followers/?count=12", {"users": [user(ZOE)], "status": "ok"})

    # -> drop rules
    cap.graphql("usePolarisLikeMediaLikeMutation", {"media_id": P1}, {"data": {"xdt_mark_media_like": {"ok": True}}})
    cap.rest("/api/v1/friendships/show_many/", {"friendship_statuses": {GSF_MAIN: {"following": True}},
                                                "status": "ok"}, method="POST")
    cap.graphql("QuickPromotionSupportIGSchemaBatchFetchQuery", {},
                {"data": {"ig_quick_promotion_batch_fetch_root": [{"pk": "77"}]}})
    cap.graphql("PolarisFeedTimelineRootV2Query", {},
                {"data": {"xdt_api__v1__feed__timeline__connection": {"edges": [
                    {"node": {"media": media(P9, P9_CODE, STRANGER, T_P1, "my lunch")}}]}}})
    cap.graphql("PolarisProfileSuggestedUsersWithPreloadableQuery", {"target_id": GSF_MAIN},
                {"data": {"xdt_api__v1__discover__chaining": {"users": [user(SUGGESTED)]}}})
    # -> no rule: listed by 'inspect unknown'
    cap.graphql("PolarisMysteryWidgetQuery", {"id": GSF_MAIN}, {"data": {"widget": {"pk": "5", "title": "?"}}})
    # -> candidate without a usable body (not JSON)
    cap.raw("GET", "https://www.instagram.com/api/v1/web/search/topsearch/?query=gsf",
            "Please wait a few minutes before you try again.", "text/plain")
    return cap


def day2() -> Capture:
    cap = Capture("2026-09-05 09:00")
    # -> doc_id drift (1001 -> 1002); newer follower count wins, the missing biography does not erase it
    cap.graphql("PolarisProfilePageContentQuery", {"id": GSF_MAIN},
                {"data": {"user": profile(GSF_MAIN, full_name="Global Sumud Flotilla", is_verified=True,
                                          follower_count=50000, following_count=12, media_count=41)}},
                doc_id="1002")
    # -> the account now calls itself gsf_italia
    cap.graphql("PolarisProfilePageContentQuery", {"id": GSF_ITALIA},
                {"data": {"user": profile(GSF_ITALIA, full_name="Global Sumud Flotilla Italia",
                                          follower_count=12000, following_count=40, media_count=13,
                                          biography="Delegazione italiana")}}, doc_id="1002")
    cap.graphql("PolarisProfilePageContentQuery", {"id": DAILY_NEWS},
                {"data": {"user": profile(DAILY_NEWS, full_name="Daily News", follower_count=9000,
                                          following_count=300, media_count=900, biography="News every day")}},
                doc_id="1002")
    cap.graphql("PolarisUserHoverCardContentV2Query", {"userID": ELIO},
                {"data": {"user": profile(ELIO, full_name="Elio", follower_count=95, following_count=60,
                                          biography="Choir in Palermo")}})

    # -> GSFREEL0002: a reel with an edited caption (its mention gets no time)
    p2 = media(P2, P2_CODE, GSF_ITALIA, T_P2, "Siamo in mare! Write to @foreign_ministry",
               media_type=2, product_type="clips", like_count=300, comment_count=6, caption_is_edited=True)
    p2["caption"]["created_at"] = T_P2_EDIT
    cap.graphql("PolarisProfilePostsQuery", {"username": "gsf_italia", "data": {"count": 12}},
                {"data": {"xdt_api__v1__feed__user_timeline_graphql_connection": {
                    "edges": [{"node": p2}], "page_info": {"has_next_page": False}}}})
    # -> COMMENTS delivered in two NDJSON parts; the deferred part sets gina's like count to 7
    cap.graphql("PolarisPostCommentsContainerQuery", {"media_id": P2},
                {"data": {"xdt_api__v1__media__media_id__comments__connection": {"edges": [
                    {"node": comment(5, ELIO, "🇵🇸🇵🇸", "2026-09-02 19:00")},
                    {"node": comment(6, FEDE, "@foreign_ministry", "2026-09-02 19:30")},
                    {"node": comment(7, GINA, "Forza ragazzi, we are with you!", "2026-09-02 20:00")},
                    {"node": comment(8, UGO, "Shame on the government for doing nothing @foreign_ministry",
                                     "2026-09-02 20:30")},
                    {"node": comment(9, ELIO, "🙏 @gina", "2026-09-02 21:00", is_edited=True)},
                    {"node": comment(11, TROLL, "💩", "2026-09-02 21:30")},
                ], "page_info": {"has_next_page": False}}}},
                ndjson=[{"path": ["xdt_api__v1__media__media_id__comments__connection", "edges", 2, "node"],
                         "data": {"comment_like_count": 7}, "label": "deferred"}])
    # -> LIKERS with the anti-hijacking prefix "for (;;);"
    cap.rest(f"/api/v1/media/{P2}/likers/", {"users": [user(u) for u in PIAZZA], "status": "ok"},
             prefix="for (;;);")
    cap.rest(f"/api/v1/friendships/{GSF_ITALIA}/followers/?count=12",
             {"users": [user(u) for u in PIAZZA], "status": "ok"})

    # -> daily_news: a joint post with gsf_main (kept) and a solo post (dropped by the whitelist)
    p3 = media(P3, P3_CODE, DAILY_NEWS, T_P3, "Interview with the crew", like_count=800, comment_count=0,
               coauthor_producers=[{"pk": GSF_MAIN, "id": GSF_MAIN, "username": "gsf_main"}])
    p4 = media(P4, P4_CODE, DAILY_NEWS, T_P4, "Weather today", like_count=50, comment_count=1,
               top_likers=["anna", "ghost_user"])
    cap.graphql("PolarisProfilePostsQuery", {"username": "daily_news", "data": {"count": 12}},
                {"data": {"xdt_api__v1__feed__user_timeline_graphql_connection": {
                    "edges": [{"node": p3}, {"node": p4}], "page_info": {"has_next_page": False}}}})
    cap.rest(f"/api/v1/media/{P3}/likers/", {"users": [user(u) for u in HARBOUR + PIAZZA], "status": "ok"})
    cap.graphql("PolarisPostCommentsContainerQuery", {"media_id": P4},
                {"data": {"xdt_api__v1__media__media_id__comments__connection": {"edges": [
                    {"node": comment(10, TROLL, "🤡", "2026-09-01 13:00")}]}}})
    # -> keep rule, but an error response / an empty list
    cap.graphql("PolarisPostCommentsContainerQuery", {"media_id": P3},
                {"errors": [{"message": "Please wait a few minutes"}], "data": None})
    cap.rest(f"/api/v1/friendships/{DAILY_NEWS}/followers/?count=12", {"users": [], "status": "ok"})

    # -> the same likers of GSFPOST0001 as on day 1, other signatures and status: the same frame
    cap.rest(f"/api/v1/media/{P1}/likers/",
             {"users": [user(u, "D2") for u in (ANNA, BEN, CARA, DAN, VIEWER)], "user_count": 5, "status": "OK",
              "extensions": {"is_final": False}})
    # -> MEDIA_DETAIL from a server-rendered page: the newer like count (150) wins over day 1 (120)
    cap.html(f"/p/{P1_CODE}/", "xdt_api__v1__media__shortcode__web_info",
             {"items": [media(P1, P1_CODE, GSF_MAIN, T_P1, "Day 1: we set sail! Follow @gsf_italia. "
                              "Press: press@gsf.example", like_count=150, comment_count=5)]})
    return cap


# ---------------------------------------------------------------------------------------------- project
def analysis_toml(llm_url: str) -> str:
    return f'''# Settings for the synthetic dataset (everything else: the defaults).
[llm]
url = "{llm_url}"                     # tests/synthetic/fake_llm.py, a keyword stand-in for llama-server
model_label = "synthetic-keyword-model"
parallel = 2

[communities]
max_df = 0.5         # 12 users: the default 0.05 would treat every shared feature as a hub
min_size = 3

[viewer]
min_community_size = 3
'''


def build(root: Path, llm_url: str = "http://127.0.0.1:8089") -> Path:
    """Write the captures, the whitelist, analysis.toml and a fixed anonymisation salt into ``root``."""
    root = Path(root)
    day1().write(root / "source" / "day1.har")
    day2().write(root / "source" / "day2.har")
    (root / "post_whitelist.txt").write_text(WHITELIST, encoding="utf-8")
    (root / "analysis.toml").write_text(analysis_toml(llm_url), encoding="utf-8")
    salt = root / "data" / "viewer_anonymize.salt"
    salt.parent.mkdir(parents=True, exist_ok=True)
    salt.write_text("synthetic-salt\n", encoding="utf-8")     # stable u_… names in the docs
    return root


if __name__ == "__main__":
    import sys

    print(f"Synthetic project written to {build(Path(sys.argv[1] if len(sys.argv) > 1 else 'synthetic'))}")
