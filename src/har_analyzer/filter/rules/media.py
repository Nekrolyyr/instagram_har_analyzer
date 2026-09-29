"""Posts, reels and reposts of profiles, single media details."""

from ..rule import Category, Rule, keep

RULES: list[Rule] = [
    keep("PROFILE_POSTS", "Posts grid of a profile (first page + pagination)", Category.MEDIA,
         "PolarisProfilePostsQuery", "PolarisProfilePostsTabContentQuery_connection"),
    keep("PROFILE_REELS", "Reels tab of a profile (first page + pagination)", Category.MEDIA,
         "PolarisProfileReelsTabContentQuery", "PolarisProfileReelsTabContentQuery_connection"),
    # Seen in captures: data.fetch__XDTUserDict.user_reposts_timeline.repost_grid_items
    # (so far always null, i.e. no visible reposts; frames are then dropped as empty).
    keep("PROFILE_REPOSTS", "Reposts tab of a profile (first page + pagination)",
         Category.REPOSTS, "PolarisProfileRepostsTabContentQuery", "/api/v1/feed/reposts/{id}/",
         api_name_regex=r"^Polaris\w*Repost\w*Query"),
    keep("MEDIA_DETAIL", "Single post / reel with coauthors, counts, facepile likers", Category.MEDIA,
         "PolarisPostRootQuery", "/api/v1/media/{id}/info/", "PolarisMobileAllCommentsPageQuery",
         "html:xdt_api__v1__media__shortcode__web_info"),
]
