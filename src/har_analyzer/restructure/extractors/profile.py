"""Profile header (full user record with counts)."""

from ...common.jsonutil import get_path
from ...frames.model import Frame
from ..shapes import is_user, parse_user, walk
from ..writer import DatasetWriter

SKIP_KEYS = frozenset({"viewer", "xdt_viewer", "extensions", "profile_context_facepile_users",
                       "profile_context_links_with_user_ids", "polaris_ordered_timeline_connection"})


def extract_profile(frame: Frame, w: DatasetWriter) -> None:
    candidates = [parse_user(u) for u in walk(frame.response, is_user, SKIP_KEYS)]
    if not candidates:
        # Partial headers (e.g. PolarisFollowListContentWrapperQuery) carry counts but no username.
        candidates = [parse_user(get_path(frame.response, "data.user"))]
    candidates = [u for u in candidates if u]
    if not candidates:
        w.error(frame, "PROFILE_INFO", "no user object found")
        return
    target = next((u for u in candidates if u["user_id"] == frame.target_id), candidates[0])
    full = target.get("username") is not None and target.get("follower_count") is not None
    w.user(target, frame, full_profile=full)
