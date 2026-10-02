"""Calls that add context about other users' content (feeds, related accounts, stories).

Feeds are dropped: they add content unrelated to the profiles under study. Related accounts
are kept (``related_accounts`` table). Switch ``drop`` / ``keep`` to change that.
"""

from ..rule import Category, Rule, drop, keep

RULES: list[Rule] = [
    drop("REELS_FEED", "Reels tab feed: reels content and their authors",
         "PolarisClipsHomeRootQuery", "PolarisClipsTabRootPaginationQuery", category=Category.CONTEXT),
    drop("HOME_FEED", "Home timeline: posts of other users",
         "PolarisFeedTimelineRootV2Query", "PolarisFeedRootPaginationCachedQuery_subscribe",
         category=Category.CONTEXT),
    keep("RELATED_ACCOUNTS", "Accounts Instagram suggests as related to a profile", Category.CONTEXT,
         "PolarisProfileSuggestedUsersWithPreloadableQuery",
         "PolarisProfileSuggestedUsersWithLazyQueryQuery"),
    keep("STORIES", "Story items of a profile (disabled by default)", Category.CONTEXT,
         api_name_regex=r"^PolarisStoriesV3ReelPage\w*Query$", enabled=False),
]
