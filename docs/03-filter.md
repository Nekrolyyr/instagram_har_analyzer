# 3. Stage 2: filter

`har-analyzer filter` decides for each frame whether its content is wanted, using a list of
labelled **keep** and **drop** rules (`src/har_analyzer/filter/rules/`). Every decision names the
rule that made it, so the rule set can be reviewed without reading code. Output:
`data/02_filtered.sqlite` with the kept frames and every decision.

![The filter decision for each frame](figures/filter-decisions.svg)

## How a frame is decided

The rules are tried in a fixed order: **all drop rules first**, then the keep rules. The first rule
that matches decides. A keep rule then still has to pass two checks, so it can never let in an
error page or an empty list:

| Check | Example in the dataset | Decision |
|---|---|---|
| a drop rule matches first | the viewer's own like (`usePolarisLikeMediaLikeMutation`) | drop |
| no rule matches at all | `PolarisMysteryWidgetQuery` | drop, *no rule matched* |
| the keep rule is switched off | suggested accounts (`RELATED_ACCOUNTS`, `enabled=False`) | drop, *rule disabled* |
| the response is an error | comments of `NEWSCOLLAB3`: `{"errors": […], "data": null}` | drop, *error response* |
| the response has no object with a `pk` | daily_news's follower list `{"users": []}` | drop, *empty payload* |

## The rules that fired

`har-analyzer inspect rules` lists every decision by rule and API name:

```
KEEP COMMENTS
          3  PolarisPostCommentsContainerQuery
          1  /api/v1/media/{id}/comments/{id}/child_comments/
KEEP FOLLOWERS
          4  /api/v1/friendships/{id}/followers/
KEEP FOLLOWING
          1  /api/v1/friendships/{id}/following/
KEEP LIKERS
          3  /api/v1/media/{id}/likers/
KEEP MEDIA_DETAIL
          1  html:xdt_api__v1__media__shortcode__web_info
KEEP PROFILE_INFO
          5  PolarisProfilePageContentQuery
          2  PolarisUserHoverCardContentV2Query
KEEP PROFILE_POSTS
          3  PolarisProfilePostsQuery
DROP COMMENTS                     <- error response
          1  PolarisPostCommentsContainerQuery
DROP DROP_ADS_PROMO
          1  QuickPromotionSupportIGSchemaBatchFetchQuery
DROP DROP_OWN_ACTIONS
          1  usePolarisLikeMediaLikeMutation
DROP DROP_VIEWER_RELATION
          1  /api/v1/friendships/show_many/
DROP DROP_VIEWER_TARGET          <- the viewer's own profile
          1  PolarisProfilePageContentQuery
DROP FOLLOWERS                    <- empty payload
          1  /api/v1/friendships/{id}/followers/
DROP HOME_FEED
          1  PolarisFeedTimelineRootV2Query
DROP RELATED_ACCOUNTS             <- rule disabled
          1  PolarisProfileSuggestedUsersWithPreloadableQuery
DROP UNMATCHED
          1  PolarisMysteryWidgetQuery
```

(The `<-` notes are added here.) Two things are worth noticing:

* The **same API name can be kept or dropped**: five `PolarisProfilePageContentQuery` frames are
  kept, the one about the viewer's own profile is dropped by `DROP_VIEWER_TARGET`, which comes
  first in the order.
* The **home feed** and the **suggested accounts** contain real accounts and posts (a stranger's
  lunch photo). They are dropped on purpose: they show what the viewer happened to see, not the
  accounts under study. That stranger never appears in the dataset.

What each rule group covers:

| Drop rules (tried first) | Keep rules |
|---|---|
| actions of the viewer (likes, follows, comments, everything ending in `Mutation`) | profile headers and hover cards |
| calls about the viewer's own profile | follower and following lists |
| the viewer's relationship to others (`show_many`) | posts and reels grids, single posts (also from HTML pages) |
| direct messages, ads and promotions, session and login calls, UI state | comments, replies and likers |
| home and reels feed, suggested accounts, stories (switched off) | |

## Unknown calls

A frame no rule matches is dropped – a new endpoint never adds data silently. It is listed so that
it can be classified:

```
$ har-analyzer inspect unknown --samples
1 api names without a rule:
     1  graphql      PolarisMysteryWidgetQuery
        {"path": "/graphql/query", "variables": {"id": "100000000001"},
         "response_keys": {"data": {"widget": {"pk": "str", "title": "str"}}}}
```

To cover it: add a `keep(…)` or `drop(…)` line to the matching module in `filter/rules/`; for a keep
rule register an extractor in `restructure/extractors/__init__.py`; then
`har-analyzer filter --rebuild` and `har-analyzer restructure`.

## Only new frames are decided

When day 2 is added, only its 14 new frames are looked at:

```
Stage 2 done: 12 new kept, 2 new dropped, 18 already filtered; 23 frames in 02_filtered.sqlite
  24 sightings of kept frames
```

(23 kept frames, one of them seen twice.) When the rule set changes, `FILTER_VERSION` in
`config.py` is raised; the next run notices the old version and decides every frame again, so all
decisions always come from one rule set. `filter --rebuild` does the same by hand.

## doc_id drift

Instagram's web client sends a `doc_id` with every GraphQL query. A new `doc_id` for a known query
name means Instagram deployed a new version of that query, and its answer may look different. In the
example, the profile query has `doc_id` 1001 on day 1 and 1002 on day 2:

```
WARNING doc_id drift: PolarisProfilePageContentQuery now uses doc_id 1002 (known: 1001) – verify its extractor
```

The frame is still kept; the warning only says: check that the dataset still gets its fields.
