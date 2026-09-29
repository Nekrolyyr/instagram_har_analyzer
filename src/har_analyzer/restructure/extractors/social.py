"""Comments (including replies) and likers of media."""

import re

from ...frames.model import Frame
from ..shapes import is_user, media_pk_of, parse_comment, parse_user, walk, walk_all
from ..writer import DatasetWriter
from .media import SKIP_KEYS as MEDIA_SKIP_KEYS

_CHILD_PATH = re.compile(r"/comments/(\d+)/child_comments")
_SKIP = frozenset({"caption", "viewer", "xdt_viewer", "extensions", "liked_by_media_coauthors"})


def _is_comment(obj) -> bool:
    return isinstance(obj, dict) and "code" not in obj and bool(obj.get("pk") or obj.get("id")) \
        and "text" in obj and isinstance(obj.get("user"), dict)


def media_pk_for(frame: Frame, w: DatasetWriter) -> str | None:
    """Media key of the frame target: a (composite) media id or a shortcode."""
    target = frame.target_id
    if not target:
        return None
    if target.replace("_", "").isdigit():
        return media_pk_of(target)
    row = w.conn.execute("SELECT media_pk FROM media WHERE code = ?", (target,)).fetchone()
    return row[0] if row else None


def extract_comments(frame: Frame, w: DatasetWriter) -> None:
    media_pk = media_pk_for(frame, w)
    child = _CHILD_PATH.search(frame.path or "")
    parent_pk = child.group(1) if child else None
    found = 0
    # walk_all also finds nested replies (preview_child_comments / child_comments).
    for obj in walk_all(frame.response, _is_comment, _SKIP):
        comment = parse_comment(obj, media_pk)
        if not comment:
            continue
        if parent_pk and comment["comment_pk"] != parent_pk and not comment["parent_comment_pk"]:
            comment["parent_comment_pk"] = parent_pk
        if not comment["media_pk"]:
            w.error(frame, "COMMENTS", f"comment {comment['comment_pk']} without media id")
            continue
        w.comment(comment, frame)
        found += 1
    if not found:
        w.error(frame, "COMMENTS", "no comments extracted")


def extract_likers(frame: Frame, w: DatasetWriter) -> None:
    media_pk = media_pk_for(frame, w)
    if not media_pk:
        w.error(frame, "LIKERS", "unknown media id")
        return
    response = frame.response or {}
    users = response.get("users") or []
    if not users and isinstance(response.get("data"), dict):   # GraphQL likers variants
        users = list(walk(response["data"], is_user, MEDIA_SKIP_KEYS))
    for obj in users:
        w.like(media_pk, w.user(parse_user(obj), frame), "likers", frame)
