"""Explicit drop rules. They are evaluated before keep rules.

Listing noise explicitly keeps the unknown-call report focused on genuinely new endpoints.
"""

from ..predicates import targets_viewer
from ..rule import Category, Rule, drop

RULES: list[Rule] = [
    drop("DROP_OWN_ACTIONS", "Mutations / actions performed by the logged-in user",
         "/api/v1/web/likes/{id}/like/", "/api/v1/web/likes/{id}/unlike/",
         "/api/v1/friendships/create/{id}/", "/api/v1/friendships/destroy/{id}/",
         "/api/v1/web/comments/{id}/add/", "/api/v1/media/seen/",
         api_name_regex=r"Mutation$"),
    drop("DROP_VIEWER_TARGET", "Calls about the logged-in user's own profile",
         predicate=targets_viewer),
    drop("DROP_VIEWER_RELATION", "Relationship status between viewer and other users",
         "/api/v1/friendships/show_many/", "/api/v1/friendships/show/{id}/"),
    drop("DROP_DIRECT", "Direct messages / inbox", api_name_regex=r"^IGD"),
    drop("DROP_ADS_PROMO", "Ads and quick promotions", "PolarisClipsAdsPoolQuery",
         api_name_regex=r"^QuickPromotion|Ads\w*Query$"),
    drop("DROP_SESSION", "Session, login and account center",
         "PolarisAPIGetFrCookieQuery", "/api/v1/web/fxcal/ig_sso_users/",
         api_name_regex=r"^PolarisCaa|Password|Login"),
    drop("DROP_UI_NOISE", "UI state without analytic value",
         "PolarisProfileNavItemBadgeQuery", "PolarisProfileNoteBubbleQuery",
         "PolarisSchoolPartnerProfileBadgeQuery",
         "PolarisProfileDirectOrPartnershipInboxMessageEligibilityQuery",
         "PolarisProfileStoryHighlightsTrayContentQuery", "PolarisStoriesV3TrayContainerQuery",
         "html:xdt_api__v1__web__accounts__get_encrypted_credentials",
         api_name_regex=r"Badge\w*Query$|^/api/v1/web/get_profile_pic_props/"),
]
