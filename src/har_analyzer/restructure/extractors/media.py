"""Media extraction: posts, reels, feeds, single media detail and reposts."""

from ...frames.model import Frame
from ...media.urls import media_resources
from ..shapes import is_media, is_user, parse_comment, parse_media, parse_user, walk
from ..writer import DatasetWriter

# Sub-trees that never contain organic media of the page: ads, carousel children, viewer.
SKIP_KEYS = frozenset({"ad", "ads", "carousel_media", "viewer", "xdt_viewer", "extensions"})


def emit_media(obj: dict, frame: Frame, w: DatasetWriter) -> str | None:
    if obj.get("ad_id") or obj.get("is_ad"):
        return None
    media = parse_media(obj)
    if not media:
        return None
    for key in ("user", "owner"):
        if is_user(obj.get(key)):
            w.user(parse_user(obj[key]), frame)
            break
    pk = w.media(media, frame)
    if not pk:
        return None
    w.author(pk, media["owner_id"], "owner")
    for res in media_resources(obj):
        w.resource(pk, res, frame)

    for co in obj.get("coauthor_producers") or []:
        w.author(pk, w.user(parse_user(co), frame), "coauthor")
    for tag in (obj.get("usertags") or {}).get("in") or []:
        if isinstance(tag, dict):
            w.tag(pk, w.user(parse_user(tag.get("user")), frame))
    for liker in obj.get("facepile_top_likers") or []:
        w.like(pk, w.user(parse_user(liker), frame), "facepile", frame)
    for username in obj.get("top_likers") or []:
        if isinstance(username, str):
            w.like_by_username(pk, username, frame)
    for c in obj.get("preview_comments") or []:
        comment = parse_comment(c, pk) if isinstance(c, dict) else None
        if comment:
            w.comment(comment, frame)
    return pk


def iter_media(frame: Frame):
    yield from walk(frame.response, is_media, SKIP_KEYS)


def extract_media(frame: Frame, w: DatasetWriter) -> None:
    for obj in iter_media(frame):
        emit_media(obj, frame, w)


def resolve_user_id(target: str | None, w: DatasetWriter) -> str | None:
    if not target:
        return None
    if target.isdigit():
        return target
    row = w.conn.execute("SELECT user_id FROM users WHERE username = ?", (target,)).fetchone()
    return row[0] if row else None


def extract_reposts(frame: Frame, w: DatasetWriter) -> None:
    """Reposts tab of a profile: every media found was reposted by the target profile."""
    reposter = resolve_user_id(frame.target_id, w)
    if not reposter:
        w.error(frame, "PROFILE_REPOSTS", "cannot resolve reposting user " + repr(frame.target_id))
    for obj in iter_media(frame):
        pk = emit_media(obj, frame, w)
        if pk and reposter:
            w.repost(pk, reposter, frame)
