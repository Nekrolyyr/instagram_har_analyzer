"""Calls that add context about other users' content (feeds, related accounts, stories)."""

from ..rule import Category, Rule, keep, drop

RULES: list[Rule] = [
    drop("REELS_FEED", "Reels tab feed: reels content and their authors", Category.CONTEXT,
         "PolarisClipsHomeRootQuery", "PolarisClipsTabRootPaginationQuery"),
    drop("HOME_FEED", "Home timeline: posts of other users", Category.CONTEXT,
         "PolarisFeedTimelineRootV2Query", "PolarisFeedRootPaginationCachedQuery_subscribe"),
    drop("RELATED_ACCOUNTS", "Accounts Instagram suggests as related to a profile", Category.CONTEXT,
         "PolarisProfileSuggestedUsersWithPreloadableQuery",
         "PolarisProfileSuggestedUsersWithLazyQueryQuery"),
    keep("STORIES", "Story items of a profile (disabled by default)", Category.CONTEXT,
         api_name_regex=r"^PolarisStoriesV3ReelPage\w*Query$", enabled=False),
]
