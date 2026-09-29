"""Profile information and follower / following lists."""

from ..rule import Category, Rule, keep

RULES: list[Rule] = [
    keep("PROFILE_INFO", "Profile header: username, bio, follower/following/media counts",
         Category.PROFILE,
         "PolarisProfilePageContentQuery", "PolarisUserHoverCardContentV2Query",
         "/api/v1/users/web_profile_info/", "/api/v1/users/{id}/info/",
         # follower list dialog header: counts and privacy, but no username
         "PolarisFollowListContentWrapperQuery"),
    keep("FOLLOWERS", "Follower list of a profile (ids + names)", Category.FOLLOWERS,
         "/api/v1/friendships/{id}/followers/"),
    keep("FOLLOWING", "Accounts a profile follows (ids + names)", Category.FOLLOWING,
         "/api/v1/friendships/{id}/following/"),
]
