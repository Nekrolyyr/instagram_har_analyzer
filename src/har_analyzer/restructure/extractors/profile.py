"""Profile header (full user record with counts)."""

from ...frames.model import Frame
from ..shapes import is_user, parse_user, walk
from ..writer import DatasetWriter

SKIP_KEYS = frozenset({"viewer", "xdt_viewer", "extensions", "profile_context_facepile_users",
                       "profile_context_links_with_user_ids", "polaris_ordered_timeline_connection"})


def extract_profile(frame: Frame, w: DatasetWriter) -> None:
    candidates = [parse_user(u) for u in walk(frame.response, is_user, SKIP_KEYS)]
    candidates = [u for u in candidates if u]
    if not candidates:
        w.error(frame, "PROFILE_INFO", "no user object found")
        return
    target = next((u for u in candidates if u["user_id"] == frame.target_id), candidates[0])
    w.user(target, frame, full_profile=target.get("follower_count") is not None)
