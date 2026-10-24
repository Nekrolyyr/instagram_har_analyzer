"""Write nodes and edges into the dataset DB.

``first_seen`` / ``last_seen`` are *observation* times: the earliest and latest capture in
which a frame containing the row was seen (from ``frame_sightings``). They say when the
pipeline saw something, not when the action happened.

For scalar attributes the non-null value of the newest observation wins (compared by
``last_seen``, so processing order does not matter), while edges are unioned.
All edges involving the logged-in viewer are dropped (the spec excludes the current
user's own interactions).
"""

import sqlite3
from collections import Counter

from ..frames.model import Frame

USER_FIELDS = ("username", "full_name", "biography", "external_url", "is_verified", "is_private",
               "account_type", "category", "follower_count", "following_count", "media_count",
               "fbid_v2")
MEDIA_FIELDS = ("code", "owner_id", "kind", "product_type", "media_type", "taken_at", "caption",
                "caption_created_at", "caption_is_edited", "like_count", "comment_count", "repost_count", "view_count", "location_pk",
                "location_name", "lat", "lng")
COMMENT_FIELDS = ("media_pk", "user_id", "parent_comment_pk", "text", "created_at", "like_count",
                  "child_comment_count", "is_edited")


def _upsert_sql(table: str, key: str, fields: tuple[str, ...], extra_update: str = "") -> str:
    cols = (key,) + fields + ("first_seen", "last_seen", "source_frame_id")
    # Newest capture wins independent of processing order (SET sees the old row values).
    newer = "excluded.last_seen >= last_seen"
    updates = [f"{f} = CASE WHEN {newer} THEN COALESCE(excluded.{f}, {f}) ELSE COALESCE({f}, excluded.{f}) END"
               for f in fields]
    updates += [
        "first_seen = MIN(first_seen, excluded.first_seen)",
        "last_seen = MAX(last_seen, excluded.last_seen)",
        f"source_frame_id = CASE WHEN {newer} THEN excluded.source_frame_id ELSE source_frame_id END",
    ]
    if extra_update:
        updates.append(extra_update)
    return (f"INSERT INTO {table} ({','.join(cols)}) VALUES ({','.join('?' * len(cols))}) "
            f"ON CONFLICT({key}) DO UPDATE SET {', '.join(updates)}")


_USER_SQL = _upsert_sql("users", "user_id", USER_FIELDS)
_MEDIA_SQL = _upsert_sql("media", "media_pk", MEDIA_FIELDS)
_COMMENT_SQL = _upsert_sql("comments", "comment_pk", COMMENT_FIELDS)


class DatasetWriter:
    def __init__(self, conn: sqlite3.Connection, viewer_ids: set[str],
                 windows: dict[str, tuple[str, str]] | None = None):
        self.conn = conn
        self.viewers = {v for v in viewer_ids if v}
        self.windows = windows or {}      # frame_id -> (first sighting, last sighting)
        self.stats: Counter = Counter()

    def seen(self, frame: Frame) -> tuple[str, str]:
        return self.windows.get(frame.frame_id, (frame.captured_at, frame.captured_at))

    def _is_viewer(self, *user_ids: str | None) -> bool:
        if any(u in self.viewers for u in user_ids if u):
            self.stats["skipped_viewer_edges"] += 1
            return True
        return False

    # ---------------------------------------------------------------- nodes

    def user(self, user: dict | None, frame: Frame, full_profile: bool = False) -> str | None:
        if not user or not user.get("user_id"):
            return None
        user_id = user["user_id"]
        if user_id in self.viewers:
            return user_id
        self.conn.execute(_USER_SQL, (user_id, *(user.get(f) for f in USER_FIELDS),
                                      *self.seen(frame), frame.frame_id))
        if full_profile:
            self.conn.execute("UPDATE users SET profile_fetched = 1 WHERE user_id = ?", (user_id,))
        if user.get("username"):
            self.conn.execute("INSERT OR IGNORE INTO username_history VALUES (?,?,?)",
                              (user_id, user["username"], self.seen(frame)[0]))
        self.stats["user_upserts"] += 1
        return user_id

    def media(self, media: dict, frame: Frame) -> str | None:
        if media.get("owner_id") in self.viewers:
            self.stats["skipped_viewer_media"] += 1
            return None
        self.conn.execute(_MEDIA_SQL, (media["media_pk"], *(media.get(f) for f in MEDIA_FIELDS),
                                       *self.seen(frame), frame.frame_id))
        self.stats["media_upserts"] += 1
        return media["media_pk"]

    def comment(self, comment: dict, frame: Frame) -> None:
        user_id = comment["user"]["user_id"]
        if self._is_viewer(user_id) or not comment.get("media_pk"):
            return
        self.user(comment["user"], frame)
        values = {**comment, "user_id": user_id}
        self.conn.execute(_COMMENT_SQL, (comment["comment_pk"], *(values.get(f) for f in COMMENT_FIELDS),
                                         *self.seen(frame), frame.frame_id))
        self.stats["comment_upserts"] += 1

    # ---------------------------------------------------------------- edges

    def _edge(self, table: str, keys: tuple[str, str], values: tuple, frame: Frame, extra: dict | None = None):
        extra = extra or {}
        cols = keys + tuple(extra) + ("first_seen", "last_seen", "source_frame_id")
        self.conn.execute(
            f"INSERT INTO {table} ({','.join(cols)}) VALUES ({','.join('?' * len(cols))}) "
            f"ON CONFLICT({','.join(keys)}) DO UPDATE SET first_seen = MIN(first_seen, excluded.first_seen), "
            f"last_seen = MAX(last_seen, excluded.last_seen)",
            (*values, *extra.values(), *self.seen(frame), frame.frame_id),
        )
        self.stats[f"{table}_edges"] += 1

    def follow(self, follower_id: str, followee_id: str, source: str, frame: Frame) -> None:
        if follower_id and followee_id and not self._is_viewer(follower_id, followee_id):
            self._edge("follows", ("follower_id", "followee_id"), (follower_id, followee_id), frame,
                       {"source": source})

    def like(self, media_pk: str, user_id: str, source: str, frame: Frame) -> None:
        if media_pk and user_id and not self._is_viewer(user_id):
            self._edge("likes", ("media_pk", "user_id"), (media_pk, user_id), frame, {"source": source})

    def like_by_username(self, media_pk: str, username: str, frame: Frame) -> None:
        self.conn.execute("INSERT OR IGNORE INTO pending_username_likes VALUES (?,?,?,?)",
                          (media_pk, username, self.seen(frame)[0], frame.frame_id))

    def repost(self, media_pk: str, user_id: str, frame: Frame) -> None:
        if media_pk and user_id and not self._is_viewer(user_id):
            self._edge("reposts", ("media_pk", "user_id"), (media_pk, user_id), frame)

    def author(self, media_pk: str, user_id: str, role: str) -> None:
        if media_pk and user_id and user_id not in self.viewers:
            self.conn.execute("INSERT OR IGNORE INTO media_authors VALUES (?,?,?)", (media_pk, user_id, role))

    def resource(self, media_pk: str, res: dict, frame: Frame) -> None:
        # The newest URL wins: it has the latest expiry.
        self.conn.execute(
            "INSERT INTO media_resources VALUES (?,?,?,?,?,?,?,?,?,?,?,?) "
            "ON CONFLICT(media_pk, position, role, cdn_key) DO UPDATE SET "
            "url = CASE WHEN excluded.last_seen >= last_seen THEN excluded.url ELSE url END, "
            "expires_at = CASE WHEN excluded.last_seen >= last_seen THEN excluded.expires_at ELSE expires_at END, "
            "first_seen = MIN(first_seen, excluded.first_seen), last_seen = MAX(last_seen, excluded.last_seen)",
            (media_pk, res["position"], res["role"], res["cdn_key"], res["url"], res.get("width"),
             res.get("height"), res.get("bandwidth"), res.get("content_length"), res.get("expires_at"),
             *self.seen(frame)))

    def tag(self, media_pk: str, user_id: str) -> None:
        if media_pk and user_id and not self._is_viewer(user_id):
            self.conn.execute("INSERT OR IGNORE INTO media_tags VALUES (?,?)", (media_pk, user_id))

    def related(self, user_id: str, related_id: str, frame: Frame) -> None:
        if user_id and related_id and not self._is_viewer(user_id, related_id):
            self.conn.execute("INSERT OR IGNORE INTO related_accounts VALUES (?,?,?)",
                              (user_id, related_id, self.seen(frame)[0]))

    def error(self, frame: Frame, rule_id: str, message: str) -> None:
        self.conn.execute("INSERT INTO extract_errors VALUES (?,?,?,?)",
                          (frame.frame_id, rule_id, frame.api_name, message))
        self.stats["extract_errors"] += 1
