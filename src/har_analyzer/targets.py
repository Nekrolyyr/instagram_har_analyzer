"""Target list for the in-browser profile collector (``collector/ig_profile_collector.js``).

Selects users whose full profile was never captured (``users.profile_fetched = 0``) – or, with
``need="follows"``, users whose follower / following lists were never captured – ranks
them by how often they appear in the dataset, and adds request templates (``doc_id``, path and
variables) taken from the newest captured frame of each query. The collector fills in the
placeholders and records the calls as a HAR file for ``har-analyzer ingest``. Follower and
following lists are plain REST calls (``/api/v1/friendships/{id}/followers|following/``); the
collector builds them itself, only their page counts are options here.
"""

import json
import logging
from datetime import datetime, timezone
from pathlib import Path

from .common.db import connect
from .config import Paths

log = logging.getLogger(__name__)

# Placeholders the collector replaces in template variables (whole string values only).
USER_ID, USERNAME, AFTER = "{user_id}", "{username}", "{after}"

# key -> (api_name, variable keys to replace with a placeholder, extra request headers)
_POSTS_HEADERS = {"X-Root-Field-Name": "xdt_api__v1__feed__user_timeline_graphql"}
QUERIES = {
    "profile": ("PolarisProfilePageContentQuery", {"id": USER_ID}, {}),
    "posts": ("PolarisProfilePostsQuery", {"username": USERNAME}, _POSTS_HEADERS),
    "posts_next": ("PolarisProfilePostsTabContentQuery_connection",
                   {"username": USERNAME, "after": AFTER}, _POSTS_HEADERS),
}

# Used only when no frame of a query has been captured yet (values from the 2026-10-01 capture).
_RELAY_POSTS = {
    "__relay_internal__pv__PolarisMultiCaptionCarouselEnabledrelayprovider": True,
    "__relay_internal__pv__PolarisShortDramaEnabledrelayprovider": True,
    "__relay_internal__pv__PolarisReelsRecoDebugOverlayEnabledrelayprovider": False,
}
_POSTS_DATA = {"count": 12, "include_reel_media_seen_timestamp": True, "include_relationship_info": True,
               "latest_besties_reel_media": True, "latest_reel_media": True}
FALLBACK_TEMPLATES = {
    "profile": ("/api/graphql", "28036671149327607", {
        "enable_integrity_filters": True, "id": USER_ID,
        "__relay_internal__pv__PolarisCannesGuardianExperienceEnabledrelayprovider": True,
        "__relay_internal__pv__PolarisCASB976ProfileEnabledrelayprovider": False,
        "__relay_internal__pv__PolarisWebSchoolsEnabledrelayprovider": False,
        "__relay_internal__pv__PolarisRepostsConsumptionEnabledrelayprovider": True,
        "__relay_internal__pv__PolarisShortDramaEnabledrelayprovider": True}),
    "posts": ("/graphql/query", "28991540097136703",
              {"data": _POSTS_DATA, "username": USERNAME, **_RELAY_POSTS}),
    "posts_next": ("/graphql/query", "29240983615539641", {
        "after": AFTER, "before": None, "data": _POSTS_DATA, "first": 12,
        "include_multi_captions": True, "last": None, "username": USERNAME, **_RELAY_POSTS}),
}

# How strongly an appearance in a table counts towards a user's priority.
SCORE_SQL = """
WITH appearances(user_id, weight) AS (
    SELECT user_id, 3 FROM comments
    UNION ALL SELECT mentioned_user_id, 2 FROM mentions WHERE mentioned_user_id IS NOT NULL
    UNION ALL SELECT author_id, 1 FROM mentions WHERE author_id IS NOT NULL
    UNION ALL SELECT user_id, 2 FROM media_authors WHERE role = 'coauthor'
    UNION ALL SELECT user_id, 1 FROM media_tags
    UNION ALL SELECT user_id, 1 FROM likes
    UNION ALL SELECT user_id, 1 FROM reposts
    UNION ALL SELECT follower_id, 1 FROM follows
    UNION ALL SELECT followee_id, 1 FROM follows
)
SELECT u.user_id, u.username, u.is_private, COALESCE(SUM(a.weight), 0) AS score
FROM users u LEFT JOIN appearances a ON a.user_id = u.user_id
WHERE {need} AND u.username IS NOT NULL
GROUP BY u.user_id
HAVING score >= ?
ORDER BY score DESC, u.user_id
"""

# Which users a target list is for: a missing profile (console collector) or missing follow lists
# (``har-analyzer browse``). A list counts as captured once a follows row came from it.
NEED_SQL = {
    "profile": "u.profile_fetched = 0",
    "follows": """NOT EXISTS (SELECT 1 FROM follows f
                        WHERE (f.followee_id = u.user_id AND f.source = 'followers_list')
                           OR (f.follower_id = u.user_id AND f.source = 'following_list'))
              AND NOT (COALESCE(u.follower_count, 1) = 0 AND COALESCE(u.following_count, 1) = 0)""",
}

DEFAULT_OPTIONS = {
    "delay_ms": [500, 500],           # pause between two users (random between min and max)
    "page_delay_ms": [2000, 5000],    # pause between two posts / follow list pages of the same user
    "follow_count": 12,               # users per follower / following page (the web app uses 12)
    "batch_size": 100,                # save a HAR chunk and take a long break after this many users
    "batch_pause_ms": [300000, 600000],
    "app_id": "936619743392459",
    "asbd_id": "359341",
}


def _replace_keys(variables, replacements: dict):
    if isinstance(variables, dict):
        return {k: replacements[k] if k in replacements else _replace_keys(v, replacements)
                for k, v in variables.items()}
    return variables


def query_templates(paths: Paths) -> dict:
    """Newest captured ``doc_id``/path/variables per query, with placeholders filled in."""
    conn = connect(paths.frames_db) if paths.frames_db.exists() else None
    templates = {}
    for key, (api_name, replacements, headers) in QUERIES.items():
        row = None
        if conn is not None:
            row = conn.execute(
                "SELECT doc_id, path, variables, captured_at FROM frames "
                "WHERE api_name = ? AND doc_id IS NOT NULL AND status = 200 "
                "ORDER BY captured_at DESC LIMIT 1", (api_name,)).fetchone()
        if row:
            path, doc_id, variables = row["path"], row["doc_id"], json.loads(row["variables"] or "{}")
            source = row["captured_at"]
        else:
            path, doc_id, variables = FALLBACK_TEMPLATES[key]
            source = "built-in fallback"
            log.warning("No captured %s frame – using the built-in doc_id %s. Record a new _USER "
                        "capture if the collector gets errors for this query.", api_name, doc_id)
        templates[key] = {
            "friendly_name": api_name,
            "path": path,
            "doc_id": doc_id,
            "variables": _replace_keys(variables, replacements),
            "headers": headers,
            "template_from": source,
        }
    if conn is not None:
        conn.close()
    return templates


def viewer_ids(paths: Paths) -> set[str]:
    if not paths.frames_db.exists():
        return set()
    conn = connect(paths.frames_db)
    try:
        return {r[0] for r in conn.execute("SELECT viewer_id FROM viewers")}
    except Exception:
        return set()
    finally:
        conn.close()


def select_targets(paths: Paths, limit: int | None = None, min_score: int = 1,
                   include_private: bool = True, excluded: set[str] = frozenset(),
                   need: str = "profile") -> list[dict]:
    conn = connect(paths.dataset_db)
    targets = []
    for row in conn.execute(SCORE_SQL.format(need=NEED_SQL[need]), (min_score,)):
        if row["user_id"] in excluded or (row["is_private"] and not include_private):
            continue
        targets.append({"user_id": row["user_id"], "username": row["username"],
                        "is_private": row["is_private"], "score": row["score"]})
        if limit and len(targets) >= limit:
            break
    conn.close()
    return targets


def build(paths: Paths, limit: int | None = 300, min_score: int = 1, include_private: bool = True,
          posts_pages: int = 1, followers_pages: int = 1, following_pages: int = 1,
          delay_ms: list[int] | None = None, need: str = "profile") -> dict:
    excluded = viewer_ids(paths)
    return {
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "need": need,
        "viewer_ids": sorted(excluded),
        "queries": query_templates(paths),
        "options": {**DEFAULT_OPTIONS, "posts_pages": posts_pages,
                    "followers_pages": followers_pages, "following_pages": following_pages,
                    "delay_ms": delay_ms or DEFAULT_OPTIONS["delay_ms"]},
        "targets": select_targets(paths, limit, min_score, include_private, excluded, need),
    }


def run(paths: Paths, out: Path | None = None, **kwargs) -> Path:
    if not paths.dataset_db.exists():
        raise SystemExit(f"{paths.dataset_db} not found – run 'har-analyzer run-all' first")
    out = out or paths.data / "targets.json"
    doc = build(paths, **kwargs)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(doc, indent=1, ensure_ascii=False), encoding="utf-8")
    conn = connect(paths.dataset_db)
    missing = conn.execute("SELECT COUNT(*) FROM users WHERE profile_fetched = 0").fetchone()[0]
    conn.close()
    log.info("%d targets written to %s (need: %s; %d users without a full profile in total)",
             len(doc["targets"]), out, doc["need"], missing)
    return out
