"""Post whitelist: keep only media authored by official accounts (``post_whitelist.txt``).

Runs as a post-pass at the end of stage 3, before mentions are built. Stages 1 and 2 stay complete,
so a whitelist change only needs ``har-analyzer restructure``. Users, follows and related accounts
are kept: the follow graph is not tied to posts.
"""

import hashlib
import logging
import sqlite3
from pathlib import Path

log = logging.getLogger(__name__)

# Tables whose rows belong to one media item and are removed together with it.
MEDIA_TABLES = ("comments", "likes", "reposts", "media_tags", "media_authors", "media_resources",
                "pending_username_likes")

SUGGEST_PATTERNS = ("sumud", "flotilla")


def load(path: Path) -> list[str] | None:
    """Lower-case usernames from the file; ``None`` if the file does not exist."""
    if not path.exists():
        return None
    names = []
    for line in path.read_text(encoding="utf-8").splitlines():
        name = line.split("#", 1)[0].strip().lstrip("@").lower()
        if name:
            names.append(name)
    return names


def file_hash(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def resolve(conn: sqlite3.Connection, names: list[str]) -> tuple[set[str], list[str]]:
    """Usernames -> user ids, also through ``username_history`` (renamed accounts)."""
    ids, unknown = set(), []
    for name in names:
        found = {r[0] for r in conn.execute(
            "SELECT user_id FROM users WHERE lower(username) = ? "
            "UNION SELECT user_id FROM username_history WHERE lower(username) = ?", (name, name))}
        if found:
            ids |= found
        else:
            unknown.append(name)
    return ids, unknown


def apply(conn: sqlite3.Connection, allowed_ids: set[str]) -> dict[str, int]:
    """Delete media without a whitelisted author plus everything attached to it.

    A media item is kept if its owner or any co-author is whitelisted. Rows in the media tables
    whose media item was never captured have no known owner and are removed as well.
    """
    conn.execute("CREATE TEMP TABLE wl_users (user_id TEXT PRIMARY KEY)")
    conn.executemany("INSERT OR IGNORE INTO wl_users VALUES (?)", [(i,) for i in allowed_ids])
    conn.execute("""
        CREATE TEMP TABLE wl_media AS
        SELECT media_pk FROM media m
         WHERE m.owner_id IN (SELECT user_id FROM wl_users)
            OR EXISTS (SELECT 1 FROM media_authors a
                        WHERE a.media_pk = m.media_pk AND a.user_id IN (SELECT user_id FROM wl_users))""")
    conn.execute("CREATE UNIQUE INDEX temp.ix_wl_media ON wl_media(media_pk)")
    stats = {
        "media_kept": conn.execute("SELECT COUNT(*) FROM wl_media").fetchone()[0],
        "media_dropped": conn.execute(
            "SELECT COUNT(*) FROM media WHERE media_pk NOT IN (SELECT media_pk FROM wl_media)").fetchone()[0],
        "media_unknown_owner": conn.execute(
            "SELECT COUNT(*) FROM media WHERE owner_id IS NULL").fetchone()[0],
    }
    for table in MEDIA_TABLES:
        cur = conn.execute(f"DELETE FROM {table} WHERE media_pk NOT IN (SELECT media_pk FROM wl_media)")
        stats[f"{table}_dropped"] = cur.rowcount
    conn.execute("DELETE FROM media WHERE media_pk NOT IN (SELECT media_pk FROM wl_media)")
    conn.execute("DROP TABLE wl_media")
    conn.execute("DROP TABLE wl_users")
    return stats


def run(conn: sqlite3.Connection, path: Path) -> dict[str, str]:
    """Apply the whitelist file if it exists. Returns ``build_info`` entries."""
    names = load(path)
    if names is None:
        log.warning("%s not found – all posts are kept (create it to analyse only official accounts; "
                    "'har-analyzer restructure --suggest-whitelist' lists candidates)", path.name)
        return {"whitelist": "none"}
    allowed, unknown = resolve(conn, names)
    for name in unknown:
        log.warning("Whitelist: %s is not in the dataset (typo?)", name)
    stats = apply(conn, allowed)
    log.info("Whitelist %s (%d accounts): kept %d media, dropped %d media, %d comments, %d likes",
             path.name, len(names), stats["media_kept"], stats["media_dropped"],
             stats["comments_dropped"], stats["likes_dropped"])
    return {"whitelist": str(path.name), "whitelist_sha256": file_hash(path),
            "whitelist_accounts": str(len(names)), **{k: str(v) for k, v in stats.items()}}


def suggest(conn: sqlite3.Connection, current: list[str] | None = None) -> list[str]:
    """Whitelist lines for accounts whose username or name contains a GSF pattern – for manual review."""
    like = " OR ".join("lower(COALESCE(u.username, '')) LIKE ? OR lower(COALESCE(u.full_name, '')) LIKE ?"
                       for _ in SUGGEST_PATTERNS)
    params = [f"%{p}%" for p in SUGGEST_PATTERNS for _ in range(2)]
    rows = conn.execute(f"""
        SELECT u.username, u.full_name, u.is_verified, u.follower_count,
               (SELECT COUNT(*) FROM media m WHERE m.owner_id = u.user_id) AS posts
          FROM users u WHERE u.username IS NOT NULL AND ({like})
         ORDER BY posts DESC, COALESCE(u.follower_count, 0) DESC, u.username""", params).fetchall()
    listed = set(current or [])
    lines = ["# Official Global Sumud Flotilla accounts – posts by all other accounts are dropped in",
             "# restructure. Suggested by name only: REVIEW before use and remove unofficial accounts.",
             "# (posts = posts in the current dataset; a filtered dataset only has posts of listed accounts)"]
    for r in rows:
        details = [r["full_name"] or "", "verified" if r["is_verified"] else "",
                   f"{r['posts']} posts", f"{r['follower_count']} followers" if r["follower_count"] else "",
                   "already listed" if r["username"].lower() in listed else ""]
        lines.append(f"{r['username']:<32} # " + ", ".join(d for d in details if d))
    return lines
