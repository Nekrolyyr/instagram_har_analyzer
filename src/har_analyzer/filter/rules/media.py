"""Posts, reels and reposts of profiles, single media details."""

from ..rule import Category, Rule, keep

RULES: list[Rule] = [
    keep("PROFILE_POSTS", "Posts grid of a profile (first page + pagination)", Category.MEDIA,
         "PolarisProfilePostsQuery", "PolarisProfilePostsTabContentQuery_connection"),
    keep("PROFILE_REELS", "Reels tab of a profile (first page + pagination)", Category.MEDIA,
         "PolarisProfileReelsTabContentQuery", "PolarisProfileReelsTabContentQuery_connection"),
    keep("PROFILE_REPOSTS", "Reposts tab of a profile (expected, not seen in captures yet)",
         Category.REPOSTS, "/api/v1/feed/reposts/{id}/",
         api_name_regex=r"^Polaris\w*Repost\w*Query"),
    keep("MEDIA_DETAIL", "Single post / reel with coauthors, counts, facepile likers", Category.MEDIA,
         "PolarisPostRootQuery", "/api/v1/media/{id}/info/", "PolarisMobileAllCommentsPageQuery",
         "html:xdt_api__v1__media__shortcode__web_info"),
]
