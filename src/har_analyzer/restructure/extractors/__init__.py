"""Registry: filter rule id -> extractor function ``(frame, writer) -> None``."""

from .friendships import extract_followers, extract_following
from .media import extract_media, extract_reposts
from .profile import extract_profile
from .related import extract_related
from .social import extract_comments, extract_likers

HANDLERS = {
    "PROFILE_INFO": extract_profile,
    "FOLLOWERS": extract_followers,
    "FOLLOWING": extract_following,
    "PROFILE_POSTS": extract_media,
    "PROFILE_REELS": extract_media,
    "PROFILE_REPOSTS": extract_reposts,
    "MEDIA_DETAIL": extract_media,
    "COMMENTS": extract_comments,
    "LIKERS": extract_likers,
    "REELS_FEED": extract_media,
    "HOME_FEED": extract_media,
    "STORIES": extract_media,
    "RELATED_ACCOUNTS": extract_related,
}

# Lower runs first: profiles and media before comments/likers/reposts, so shortcodes and
# usernames used as targets by later frames can be resolved. Ties keep capture order.
PRIORITY = {"PROFILE_INFO": 0, "MEDIA_DETAIL": 1, "PROFILE_POSTS": 1, "PROFILE_REELS": 1,
            "REELS_FEED": 1, "HOME_FEED": 1, "STORIES": 1}
DEFAULT_PRIORITY = 2
