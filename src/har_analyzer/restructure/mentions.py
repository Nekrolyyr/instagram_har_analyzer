"""@username mentions in comment texts and captions.

A mention inherits the exact time of the comment or caption it appears in.
"""

import re
import sqlite3
from typing import Iterator

# Instagram usernames: letters, digits, "." and "_", at most 30 characters. The negative
# look-behind skips e-mail addresses (name@host) and "@@" sequences.
_MENTION = re.compile(r"(?<![\w.@])@([A-Za-z0-9._]{1,30})")


def extract_usernames(text: str | None) -> list[str]:
    if not text:
        return []
    names = []
    for raw in _MENTION.findall(text):
        name = raw.rstrip(".").lower()        # a trailing "." ends the sentence, not the name
        if name and name not in names:
            names.append(name)
    return names


def _sources(conn: sqlite3.Connection) -> Iterator[tuple]:
    """(source_type, pk, media_pk, author, text, created_at, time_source) per comment / caption.

    Edited texts get no time: the mention may have been added by the (last) edit, so neither
    the creation nor the edit time is known to be the mention time.
    """
    for pk, media_pk, author, text, created_at, edited in conn.execute(
            "SELECT comment_pk, media_pk, user_id, text, created_at, is_edited FROM comments"):
        if edited:
            yield "comment", pk, media_pk, author, text, None, None
        else:
            yield "comment", pk, media_pk, author, text, created_at, "comments.created_at"
    for media_pk, owner, caption, edited, taken_at in conn.execute(
            "SELECT media_pk, owner_id, caption, caption_is_edited, taken_at FROM media"):
        # Unedited caption: the mention became public when the media was published.
        if edited:
            yield "caption", media_pk, media_pk, owner, caption, None, None
        else:
            yield "caption", media_pk, media_pk, owner, caption, taken_at, "media.taken_at"


def build_mentions(conn: sqlite3.Connection, viewer_usernames: set[str]) -> tuple[int, int]:
    """Fill ``mentions`` from comments and captions. Returns (mentions, resolved)."""
    skip = {u.lower() for u in viewer_usernames if u}
    rows = []
    for source_type, pk, media_pk, author, text, created_at, time_source in _sources(conn):
        for name in extract_usernames(text):
            if name in skip:
                continue
            rows.append((source_type, pk, media_pk, author, name, None, created_at, time_source))
    conn.executemany("INSERT OR IGNORE INTO mentions VALUES (?,?,?,?,?,?,?,?)", rows)
    conn.execute("""
        UPDATE mentions SET mentioned_user_id =
            (SELECT u.user_id FROM users u WHERE lower(u.username) = mentions.mentioned_username)
    """)
    total, resolved = conn.execute(
        "SELECT COUNT(*), COUNT(mentioned_user_id) FROM mentions").fetchone()
    return total, resolved
