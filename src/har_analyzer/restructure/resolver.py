"""Post-processing that needs the complete node tables: username -> user id resolution."""

import sqlite3


def resolve_username_likes(conn: sqlite3.Connection, viewer_ids: set[str]) -> tuple[int, int]:
    """Turn ``top_likers`` usernames into like edges. Returns (resolved, unresolved)."""
    viewers = tuple(viewer_ids) or ("",)
    marks = ",".join("?" * len(viewers))
    before = conn.total_changes
    conn.execute(f"""
        INSERT INTO likes (media_pk, user_id, source, first_seen, last_seen, source_frame_id)
        SELECT p.media_pk, u.user_id, 'top_likers', p.seen_at, p.seen_at, p.source_frame_id
          FROM pending_username_likes p
          JOIN users u ON u.username = p.username
         WHERE u.user_id NOT IN ({marks})
        ON CONFLICT(media_pk, user_id) DO NOTHING
    """, viewers)
    resolved = conn.total_changes - before
    conn.execute("""
        INSERT INTO unresolved_usernames (username, occurrences)
        SELECT p.username, COUNT(*) FROM pending_username_likes p
         WHERE NOT EXISTS (SELECT 1 FROM users u WHERE u.username = p.username)
         GROUP BY p.username
    """)
    unresolved = conn.execute("SELECT COUNT(*) FROM unresolved_usernames").fetchone()[0]
    return resolved, unresolved
