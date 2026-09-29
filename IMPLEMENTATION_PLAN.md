# Implementation Plan – Instagram HAR Analyzer

Based on `APPLICATION.md`. The open ToDos are answered in section 2. The answers come from
analysing the two captures in `/source` (`network-log-2026-09-29T07-32-23.har`: 2 215 entries / 307 MB,
`network-log-2026-09-29T07-58-18.har`: 1 167 entries / 131 MB, both written by "Network Logger 1.3.0").

---

## 1. Findings from the sample captures

| Observation | Consequence for the design |
|---|---|
| About 85 % of entries are media and static assets (`*.fbcdn.net`, `static.cdninstagram.com`, `image/*`, `video/mp4`, JS/CSS). | Ingestion pre-filter drops them by host and MIME type before any JSON parsing. |
| Useful data comes from only three kinds of call: **GraphQL** (`POST /graphql/query`, `POST /api/graphql`), **REST** (`/api/v1/...`) and **server-rendered HTML** (e.g. `/p/{shortcode}/` embeds `xdt_api__v1__media__shortcode__web_info` in `<script type="application/json" data-sjs>` blocks). | Frames get an `api_kind` of `graphql`, `rest` or `html_preload`. The HTML extractor turns embedded payloads into frames of their own. |
| GraphQL calls are identified by `fb_api_req_friendly_name` and `doc_id` in the form-encoded request body. `variables` holds the target ids (`id`, `user_id`, `media_id`, `shortcode`, `after` cursor). | `api_name` is the friendly name. Filter rules match on it. Variables are stored parsed. |
| REST paths contain numeric ids (`/api/v1/friendships/{id}/followers/`). | Normalise them to a `path_template`, and keep the extracted id as `target_id`. |
| Many bodies are base64 encoded (431 and 330 entries). `/ajax/*` bodies start with `for (;;);`. GraphQL bodies can be newline-delimited JSON chunks (`@defer`/`@stream`), although none appeared in the samples. | A body decoder handles base64, strips the `for (;;);` prefix and parses multiple JSON chunks. |
| The logged-in viewer (`78131385555`) appears in the `ds_user_id` cookie and in `data.viewer.user` / `data.xdt_viewer.user`. The responses also contain viewer-relative fields (`has_liked`, `friendship_status`, `show_many`). | The viewer id is detected per file. Only the id is stored, never the cookie. The viewer's own interactions and viewer-relative fields are removed, as the spec requires ("current user's interactions are not relevant"). |
| The same object is fetched repeatedly (profile queries appear 15×) and across files. GraphQL responses carry volatile `extensions.server_metadata` timestamps. | The deduplication hash is computed over a *normalised* request and response (see 2.1). |
| HAR files are large (300 MB+). | Parse them as a stream (`ijson`) instead of `json.load`. |

---

## 2. Answers to the ToDos

### 2.1 TODO (Ingestion): database structure and file type for traversal and duplicate lookup

**Decision: one SQLite database per stage** (`data/01_frames.sqlite`, `data/02_filtered.sqlite`, `data/03_dataset.sqlite`).

Reasons:
- It's a single file, it ships with Python, and it supports transactions, so an interrupted run can't corrupt earlier results.
- Duplicate lookup uses the `PRIMARY KEY` (B-tree), so `INSERT OR IGNORE` costs O(log n) and ingestion can run repeatedly and incrementally, as the spec requires.
- It can be browsed with DB Browser for SQLite, Datasette, pandas (`read_sql`), DuckDB (`ATTACH`) or any BI tool.
- Parquet was considered and rejected for stages 1 and 2. It is excellent for column scans but poor for incremental appends and per-row duplicate checks. It remains an optional **export** format for stage 3.

Large response bodies are stored as **zlib-compressed JSON BLOBs**, which keeps the DB about 5–10× smaller. Metadata columns stay uncompressed and indexed.

**Two dedup levels:**
1. **File level.** Table `ingested_files(file_sha256 PK, file_name, entry_count, frames_added, ingested_at)`. A HAR file that was already ingested is skipped immediately.
2. **Frame level.** `frame_id = sha256(canonical_json({api_kind, api_name, path_template, target_id, normalised_variables, normalised_response}))`:
   - `normalised_variables` removes volatile keys: `__relay_internal__pv__*`, `device_id`, `fb_dtsg`, `jazoest`, `lsd`, `__req`, `__s`, `__hsi` and similar.
   - `normalised_response` removes `extensions` (`server_metadata`, `all_video_dash_prefetch_representations`), `organic_tracking_token` and signed CDN URL query strings.
   - Identical data captured in two sessions therefore collapses into one frame. The same query with a *changed* response (for example a new like count) becomes a new frame, which preserves the change over time.

### 2.2 TODO (Data Frame): data structure

```python
@dataclass(frozen=True)
class Frame:
    frame_id: str            # sha256, see 2.1 (PRIMARY KEY)
    api_kind: str            # "graphql" | "rest" | "html_preload"
    api_name: str            # GraphQL friendly name, REST path_template or HTML root key
    doc_id: str | None       # GraphQL persisted query id (changes when IG deploys)
    method: str
    host: str
    path: str                # original path
    path_template: str       # /api/v1/media/{id}/likers/
    target_id: str | None    # id from the path or the main variable (id/user_id/media_id/shortcode)
    query_params: dict       # URL query (e.g. count=12, max_id=…)
    variables: dict          # parsed GraphQL variables (not normalised, kept for context)
    cursor: str | None       # pagination cursor ("after" / "max_id"), used to chain pages
    status: int
    mime_type: str
    response: dict | list    # decoded JSON (stored compressed)
    response_size: int
    viewer_id: str | None    # logged-in user of the capture, used to exclude own interactions
    captured_at: datetime    # HAR startedDateTime
    source_file: str         # HAR file name
    source_entry_index: int
    ingest_version: int      # bump when parsing logic changes, so frames can be re-ingested
```

SQLite table `frames` with the same columns, plus indexes on `(api_name)`, `(api_kind, api_name)`,
`(target_id)` and `(captured_at)`. **Request headers and cookies are never stored**, because they contain session tokens.

### 2.3 TODO (Filtering): rules that fulfil the criteria

The filter is an **allow-list**: anything no rule keeps is dropped. Each rule is a small declarative object
with a human-readable label, as the spec asks, so adjusting a rule means editing one line:

```python
@dataclass(frozen=True)
class Rule:
    id: str                      # "COMMENTS_GRAPHQL"
    label: str                   # "Comments of a post/reel (GraphQL, first page + pagination)"
    category: Category           # PROFILE, FOLLOWERS, FOLLOWING, MEDIA, COMMENTS, LIKERS, REPOSTS, CONTEXT
    action: Literal["keep", "drop"]
    api_kind: str | None = None
    api_names: frozenset[str] = frozenset()   # exact friendly names / path templates
    api_name_regex: str | None = None
    predicate: Callable[[Frame], bool] | None = None   # optional extra check on the response
```

Rules are grouped in modules (`rules/profile.py`, `rules/media.py`, …). The first matching rule wins,
and **drop rules are evaluated first**.

**Keep rules** (verified in the samples unless marked *expected*):

| Rule id | Category | Matches | Provides |
|---|---|---|---|
| `PROFILE_INFO` | PROFILE | `PolarisProfilePageContentQuery`, `PolarisUserHoverCardContentV2Query` | username, full name, bio, follower/following/media count, verified, private, account type |
| `PROFILE_POSTS` | MEDIA | `PolarisProfilePostsQuery`, `PolarisProfilePostsTabContentQuery_connection` | posts of a profile: author, like/comment/repost count, caption, location, top likers |
| `PROFILE_REELS` | MEDIA | `PolarisProfileReelsTabContentQuery`, `PolarisProfileReelsTabContentQuery_connection` | reels of a profile |
| `PROFILE_REPOSTS` *(expected)* | REPOSTS | regex `Repost` in friendly name, `/api/v1/feed/reposts/…` | reposts of a profile (not in the samples yet) |
| `FOLLOWERS` | FOLLOWERS | `/api/v1/friendships/{id}/followers/` | follower ids and names of `target_id` |
| `FOLLOWING` | FOLLOWING | `/api/v1/friendships/{id}/following/` | followee ids and names of `target_id` |
| `MEDIA_DETAIL` | MEDIA | `PolarisPostRootQuery`, `/api/v1/media/{id}/info/`, `PolarisMobileAllCommentsPageQuery`, `html_preload:xdt_api__v1__media__shortcode__web_info` | single post/reel incl. coauthors, facepile likers, counts |
| `COMMENTS` | COMMENTS | `PolarisPostCommentsContainerQuery`, `PolarisPostCommentsPaginationQuery`, `/api/v1/media/{id}/comments/`, *(expected)* `/api/v1/media/{id}/comments/{id}/child_comments/`, `…ChildCommentsQuery` | comments, commenting users, replies (`parent_comment_id`) |
| `LIKERS` | LIKERS | `/api/v1/media/{id}/likers/`, *(expected)* `…LikersQuery` | liking users |
| `REELS_FEED` | CONTEXT | `PolarisClipsHomeRootQuery`, `PolarisClipsTabRootPaginationQuery` | reels content and authors |
| `HOME_FEED` | CONTEXT | `PolarisFeedTimelineRootV2Query`, `PolarisFeedRootPaginationCachedQuery_subscribe` | posts by other users (context) |
| `RELATED_ACCOUNTS` | CONTEXT | `PolarisProfileSuggestedUsersWithPreloadableQuery` (`xdt_api__v1__discover__chaining`) | accounts IG considers related to a profile |
| `STORIES` *(off by default)* | CONTEXT | `PolarisStoriesV3ReelPageStandaloneQuery` | story items of a profile |

**Drop rules** (explicit, so they don't show up in the "unknown" report):

| Rule id | Matches | Reason |
|---|---|---|
| `DROP_OWN_ACTIONS` | `*Mutation` (e.g. `PolarisStoriesV3SeenMutation`), `/api/v1/web/likes/…/like/`, `/friendships/create/` | current user's actions |
| `DROP_VIEWER_RELATION` | `/api/v1/friendships/show_many/` | viewer ↔ user relationship only |
| `DROP_DIRECT` | `IGD*` (`IGDBadgeCountOffMsysQuery`, `IGDChatTabsJewelOffMsysQuery`, `IGDOmniPickerNullStateListQuery`) | direct messages / inbox |
| `DROP_ADS_PROMO` | `QuickPromotion*`, `PolarisClipsAdsPoolQuery` | ads and promotions |
| `DROP_SESSION` | `PolarisAPIGetFrCookieQuery`, `PolarisCaaFeta*`, `/api/v1/web/fxcal/ig_sso_users/` | session and login |
| `DROP_UI_NOISE` | `PolarisProfileNavItemBadgeQuery`, `PolarisProfileNoteBubbleQuery`, `PolarisSchoolPartnerProfileBadgeQuery`, `PolarisProfileDirectOrPartnershipInboxMessageEligibilityQuery`, `PolarisProfileStoryHighlightsTrayContentQuery`, `PolarisStoriesV3TrayContainerQuery` | UI state without analytic value |

**Predicates** on top of name matching:
- `status == 200` and the response has no top-level `errors` without `data`. Partial `errors` alongside data are kept, as seen in `…PostsTabContentQuery_connection`.
- The payload is not empty (e.g. `edges == []` is dropped).

**Unknown-call report.** `har-analyzer filter --report-unknown` lists every `api_name` that no rule matched, with its count and a sample response key tree. New Instagram endpoints are found this way and turned into rules, which makes the ruleset maintainable over time.

Output table `filtered_frames` in `02_filtered.sqlite`: the full frame plus `rule_id`, `category` and `filter_version`.

### 2.4 TODO (Data Restructure): data structure for the final dataset

A normalised **relational graph schema** in `03_dataset.sqlite`. Nodes are users, media and comments. Edges are
follows, likes, comments, reposts, coauthorship and related accounts. Every edge records **where and when**
it was observed (`first_seen`, `last_seen`, `source_frame_id`), so analyses can judge completeness and freshness.

```sql
-- Nodes
CREATE TABLE users (
  user_id TEXT PRIMARY KEY,           -- IG pk (string, exceeds 2^53)
  username TEXT, full_name TEXT, biography TEXT, external_url TEXT,
  is_verified INTEGER, is_private INTEGER, account_type INTEGER, category TEXT,
  follower_count INTEGER, following_count INTEGER, media_count INTEGER,
  fbid_v2 TEXT, first_seen TEXT, last_seen TEXT, source_frame_id TEXT
);
CREATE TABLE username_history (user_id TEXT, username TEXT, seen_at TEXT, PRIMARY KEY(user_id, username));

CREATE TABLE media (
  media_pk TEXT PRIMARY KEY,          -- "3992239940506311599"
  code TEXT UNIQUE,                   -- shortcode "DdnSRL4AVuv" (URL /p/{code}/)
  owner_id TEXT REFERENCES users,
  kind TEXT,                          -- post | reel | carousel | story   (from product_type + media_type)
  taken_at INTEGER, caption TEXT,
  like_count INTEGER, comment_count INTEGER, repost_count INTEGER, view_count INTEGER,
  location_pk TEXT, location_name TEXT, lat REAL, lng REAL,
  first_seen TEXT, last_seen TEXT, source_frame_id TEXT
);

CREATE TABLE comments (
  comment_pk TEXT PRIMARY KEY,
  media_pk TEXT REFERENCES media,
  user_id TEXT REFERENCES users,
  parent_comment_pk TEXT,             -- NULL = top-level, else reply
  text TEXT, created_at INTEGER, like_count INTEGER, child_comment_count INTEGER,
  source_frame_id TEXT
);

-- Edges
CREATE TABLE follows      (follower_id TEXT, followee_id TEXT, first_seen TEXT, last_seen TEXT, source TEXT, source_frame_id TEXT,
                           PRIMARY KEY (follower_id, followee_id));   -- from followers AND following lists
CREATE TABLE likes        (media_pk TEXT, user_id TEXT, source TEXT,  -- 'likers' | 'top_likers' | 'facepile'
                           first_seen TEXT, source_frame_id TEXT, PRIMARY KEY (media_pk, user_id));
CREATE TABLE reposts      (media_pk TEXT, user_id TEXT, first_seen TEXT, source_frame_id TEXT, PRIMARY KEY (media_pk, user_id));
CREATE TABLE media_authors(media_pk TEXT, user_id TEXT, role TEXT,    -- 'owner' | 'coauthor'
                           PRIMARY KEY (media_pk, user_id));
CREATE TABLE related_accounts (user_id TEXT, related_user_id TEXT, first_seen TEXT, PRIMARY KEY (user_id, related_user_id));

-- Collection completeness (e.g. 12 of 22 535 followers captured)
CREATE TABLE coverage (entity_type TEXT, entity_id TEXT, relation TEXT,  -- ('user','745…','followers')
                       expected INTEGER, collected INTEGER, PRIMARY KEY (entity_type, entity_id, relation));
```

The **row-based views** the spec asks for are built on top as SQL views, so they never drift from the base tables:

```sql
CREATE VIEW v_profile AS        -- Profile: follower ids, follows ids, repost ids
SELECT u.*,
  (SELECT json_group_array(follower_id) FROM follows WHERE followee_id = u.user_id) AS follower_ids,
  (SELECT json_group_array(followee_id) FROM follows WHERE follower_id = u.user_id) AS follows_ids,
  (SELECT json_group_array(r.media_pk) FROM reposts r WHERE r.user_id = u.user_id)  AS repost_media_ids
FROM users u;

CREATE VIEW v_media AS          -- Post/Reel: authors, likes, like user ids, comments, comment user ids, repost user ids
SELECT m.*,
  (SELECT json_group_array(user_id) FROM media_authors WHERE media_pk = m.media_pk) AS author_ids,
  (SELECT json_group_array(user_id) FROM likes         WHERE media_pk = m.media_pk) AS like_user_ids,
  (SELECT json_group_array(json_object('id', comment_pk, 'user', user_id, 'text', text, 'parent', parent_comment_pk))
     FROM comments WHERE media_pk = m.media_pk)                                     AS comments,
  (SELECT json_group_array(DISTINCT user_id) FROM comments WHERE media_pk = m.media_pk) AS comment_user_ids,
  (SELECT json_group_array(user_id) FROM reposts       WHERE media_pk = m.media_pk) AS repost_user_ids
FROM media m;
```

Optional exports for analysis tools: `export --format parquet` (one file per table) and
`export --format graphml|gexf` (for Gephi/networkx: users and media as nodes, the edge tables as typed edges).

**Resolution rules** (the context-sensitive part):
- `top_likers` contains only usernames. They are resolved to `user_id` through `users.username`. Unresolved names go to `unresolved_usernames` and are retried on every run.
- Followers of `X` (`/friendships/X/followers/`) become edges `(user → X)`. Following of `X` become edges `(X → user)`.
- Media ids appear as `pk` (`3992…`) and as `id` (`3992…_12617109` = pk_ownerId). `pk` is the canonical key. The owner can be derived from the suffix when the `user` object is missing.
- For the same entity, the frame with the newest `captured_at` wins for scalar attributes such as counts. Edges are unioned.
- **Viewer exclusion.** Edges where the actor is `viewer_id` are dropped: the viewer's likes, follows and comments. Viewer-relative fields (`has_liked`, `friendship_status`, `has_viewer_saved`, `mutual_followers_count`) are never copied.

---

## 3. Architecture and project layout

```
Instagram_HAR_analyzer/
├── pyproject.toml                # deps + console script "har-analyzer"
├── APPLICATION.md / IMPLEMENTATION_PLAN.md
├── source/                       # input *.har (gitignored)
├── data/                         # 01_frames / 02_filtered / 03_dataset .sqlite (gitignored)
├── src/har_analyzer/
│   ├── cli.py                    # argparse: ingest | filter | restructure | run-all | inspect | export
│   ├── config.py                 # paths, versions, volatile-key lists
│   ├── common/
│   │   ├── db.py                 # connection helper, schema migration, WAL mode
│   │   ├── jsonutil.py           # canonical_json, compress/decompress, safe get_path()
│   │   └── logging.py
│   ├── ingest/
│   │   ├── har_reader.py         # ijson streaming over log.entries.item
│   │   ├── prefilter.py          # host/MIME/path deny-list (media, static, tracking, logging)
│   │   ├── body_decoder.py       # base64, "for (;;);", multi-chunk NDJSON
│   │   ├── classifier.py         # api_kind, api_name, path_template, target_id, cursor
│   │   ├── html_preload.py       # extract data-sjs JSON from HTML → synthetic frames
│   │   ├── viewer.py             # detect viewer id (ds_user_id / viewer.user.id)
│   │   └── pipeline.py           # orchestrates, batch INSERT OR IGNORE
│   ├── frames/
│   │   ├── model.py              # Frame dataclass
│   │   ├── normalize.py          # strip volatile keys
│   │   └── hashing.py            # frame_id
│   ├── filter/
│   │   ├── rule.py               # Rule, Category
│   │   ├── rules/                # profile.py, social.py, media.py, comments.py, context.py, drop.py
│   │   ├── engine.py             # evaluate, write filtered_frames
│   │   └── report.py             # unknown-call report
│   └── restructure/
│       ├── schema.sql            # tables + views from 2.4
│       ├── extractors/           # one module per data shape, registered by rule_id
│       │   ├── user.py           # parse any XDTUserDict → UserRecord (reused everywhere)
│       │   ├── media.py          # parse any XDTMediaDict → MediaRecord (+ authors, top likers)
│       │   ├── profile.py, friendships.py, comments.py, likers.py, feeds.py, related.py
│       ├── resolver.py           # username→id, media id forms, newest-wins merge
│       ├── writer.py             # UPSERTs, coverage table
│       └── export.py             # parquet / graphml
└── tests/
    ├── fixtures/                 # small SYNTHETIC HAR snippets (no real personal data)
    └── test_*.py
```

**Dependencies:** Python 3.11 (existing `.venv`). `ijson` for streaming. Optional: `orjson` for speed, `pyarrow` for the Parquet export, `networkx` for the GraphML export, `pytest` for tests. Everything else uses the standard library (`sqlite3`, `zlib`, `hashlib`, `argparse`, `dataclasses`).

**Design principle:** extractors parse **object shapes** (`XDTUserDict`, `XDTMediaDict`, `XDTCommentDict`), not endpoints. The same user and media dicts appear in more than ten different queries, so one parser for each shape plus a thin per-rule "where are the objects in this response" mapping keeps the code small, and it survives Instagram renaming its queries.

---

## 4. Implementation steps (milestones)

### M0 – Project setup (0.5 d)
- `pyproject.toml` (src layout, console script), `pytest`, `ruff`.
- Extend `.gitignore` with `data/`, `*.sqlite`, `.venv/`, and keep `/source/*.har`.
- Build synthetic test fixtures: one small HAR per endpoint type, with fake ids and names.

### M1 – Ingestion (2 d)
1. `har_reader`: stream the entries and yield `(index, entry)`.
2. `prefilter`: keep only `*.instagram.com` hosts with JSON/HTML responses. Drop `fbcdn`, `cdninstagram`, `graph.instagram.com` (logging), `facebook.com`, and paths such as `/ajax/bz`, `/ajax/bulk-route-definitions/`, `/ajax/navigation/`, `/ajax/bootloader-endpoint/`, `/logging_client_events`, `/error/*`, `/video/unified_cvc/`, `/rsrc.php/*`, `/btmanifest/*`, `/ws/*`, and `OPTIONS` requests.
3. `body_decoder`, `classifier`, `html_preload`, `viewer`.
4. `normalize` and `hashing`, then batch insert frames (1 000 per transaction) and record `ingested_files`.
5. CLI `har-analyzer ingest [--source source/] [--force]` prints a summary: entries, prefiltered, frames new, duplicates.
- **Acceptance:** re-running on the same file adds 0 frames. Ingesting both sample files gives at most about 333 frames (332 API calls plus 1 HTML preload), and fewer after dedup. Peak memory stays under 500 MB for the 307 MB file.

### M2 – Filtering (1.5 d)
1. `Rule` model, rule modules from 2.3 and the engine (drop rules first, first match wins).
2. Write `filtered_frames` incrementally, processing only frames not yet in stage 2 unless `--rebuild`, which is needed when rules change.
3. `inspect` / `--report-unknown` command.
- **Acceptance:** every `api_name` seen in the samples is covered by a keep or drop rule, so the unknown report is empty for the samples. There is one unit test per rule.

### M3 – Restructure (3 d)
1. `schema.sql` and migration.
2. Shape parsers (`user.py`, `media.py`, `comments`), then per-rule locators such as `data.xdt_api__v1__feed__user_timeline_graphql_connection.edges[].node`.
3. `resolver`: username resolution, media id normalisation, newest-wins merge, viewer exclusion.
4. `writer`: UPSERTs, `coverage` (e.g. `follower_count` vs collected followers, `comment_count` vs collected comments).
5. Full rebuild by default (`restructure --rebuild`). It is deterministic and fast, because stage 2 is small.
- **Acceptance:** for sample post `DdnSRL4AVuv`, `v_media` shows the owner `12617109`, coauthor `327342886`, `like_count` 439 and the fetched comments with their users. For profile `74597563843`, `v_profile` lists the captured follower and following ids. The viewer `78131385555` has no outgoing edges.

### M4 – Export and convenience (1 d)
- `export --format parquet|graphml`.
- `run-all` runs the three stages in sequence.
- README with example queries (top commenters, follower overlap between profiles, co-liker network).

### M5 – Hardening (ongoing)
- Log (not crash) when a response doesn't match the expected shape. Record `extract_errors(frame_id, rule_id, error)`.
- Check `doc_id` drift: when a known friendly name comes with a new `doc_id`, log it (IG deploy) and verify the parser still works.
- Performance: `PRAGMA journal_mode=WAL`, executemany, orjson.

---

## 5. Testing strategy

- **Unit:** body decoder (base64, prefix, NDJSON), classifier (path template, target id), normaliser and hash stability (same data with different timestamps gives the same hash), every filter rule, and every shape parser.
- **Integration:** a synthetic HAR runs through all three stages, and the test asserts on `v_profile` and `v_media` rows.
- **Regression on real data (local only, not in CI or git):** a script runs the pipeline on `/source` and compares the table counts against a stored baseline.

## 6. Privacy and safety notes

- HAR files contain session cookies, CSRF tokens and `fb_dtsg`. The ingestion step never persists request headers, cookies or form tokens. It stores only the viewer's numeric id, and only for exclusion.
- `data/` and `source/` stay out of git. Test fixtures must be synthetic.
- The dataset contains personal data of third parties (usernames, comments). Keep it local and restrict access. If results are published, consider pseudonymising `user_id` and `username` (a salted hash) with an `export --pseudonymize` flag.

## 7. Implementation status and deviations from this plan

All milestones M0–M5 are implemented. Results on the two sample captures:

- 219 unique frames were ingested. After filtering, 119 remain.
- The dataset holds 986 users, 164 media, 54 comments, 367 follows, 162 likes, 566 media-author rows, 435 tags and 392 related-account rows, with 0 extract errors.
- A full `run-all` takes about 5 s.
- Peak memory while ingesting the 307 MB file is 58 MB.

Deviations:
- `coverage` is a **view** (`v_coverage`) instead of a table, so it can never drift from the edge tables.
- Two tables were added. `media_tags` stores tagged users, because media carry `usertags`. `username_history` stores every username seen for a user.
- Home-feed ads (`node.ad.items`, `ad_id`) and carousel children are excluded explicitly.
- Profile HTML pages (`/{username}/`) carry no preloaded data. Only `/p/{code}/` pages do.
- Scalar attributes use timestamp-based "newest wins" (`CASE WHEN excluded.last_seen >= last_seen`), so the extractor processing order doesn't matter.
- Added: `har-analyzer check` (regression baseline in `data/baseline.json`) and a `doc_ids` table in stage 2 that logs query version drift.

## 8. Open points / assumptions to confirm

1. **Reposts.** The third capture (`…11-46-20.har`) contains the repost endpoint: `PolarisProfileRepostsTabContentQuery` (variable `user_id`), with the response at `data.fetch__XDTUserDict.user_reposts_timeline.repost_grid_items`. In all 9 calls Instagram returned `repost_grid_items: null`, meaning none of those profiles had visible reposts. No other call in any capture names reposting users; only `media_repost_count` exists. The rule and extractor are in place, and the extractor finds media anywhere inside the grid items. The exact item shape still needs to be confirmed with a profile that has reposts.
2. **Comments.** Replies (`PolarisPostChildCommentsQuery`) are now confirmed and extracted with media id and `parent_comment_pk`. For some posts the *first* comment page (`PolarisPostCommentsContainerQuery`) was not in the capture, only later pages and replies. It was probably served from the browser cache or loaded before recording started, so a few replies point to parent comments that aren't in the dataset. `/ajax/route-definition/` only carries preloader references, no data. **Likers of reels / GraphQL likers** and **comment likers** have still not been captured.
3. **Story data** is off by default. Enable it if stories count as "further context".
4. **Home feed and reels feed** are kept as CONTEXT. They add many posts that are unrelated to the profiles under study. Disable those two rules if the dataset should contain only the profiles browsed on purpose.
