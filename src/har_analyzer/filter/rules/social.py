"""Interactions of other users with content: comments and likes."""

from ..rule import Category, Rule, keep

RULES: list[Rule] = [
    keep("COMMENTS", "Comments + replies of a post/reel (first page, pagination, child comments)",
         Category.COMMENTS,
         "PolarisPostCommentsContainerQuery", "PolarisPostCommentsPaginationQuery",
         "/api/v1/media/{id}/comments/", "/api/v1/media/{id}/comments/{id}/child_comments/",
         "html:xdt_api__v1__media__media_id__comments__connection",
         api_name_regex=r"^Polaris\w*ChildComments\w*Query"),
    keep("LIKERS", "Users who liked a post/reel", Category.LIKERS,
         "/api/v1/media/{id}/likers/", api_name_regex=r"^Polaris\w*Likers\w*Query"),
]
