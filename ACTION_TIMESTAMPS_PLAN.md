# Plan – When did actions happen? (post, tag, like, comment, follow, repost)

## 1. What the captured data contains

I scanned every timestamp-like field in all kept frames of the three captures:

| Action | Timestamp in the data? | Field | Precision | Already stored? |
|---|---|---|---|---|
| **Posting** a post/reel | ✅ yes | `taken_at` (all media shapes). `caption.created_at` is the caption time, together with `caption_is_edited`. | exact, to the second (unix, UTC) | `media.taken_at` yes. Caption time and edit flag no. |
| **Commenting / replying** | ✅ yes | `created_at` on every comment and reply (GraphQL and REST) | exact, to the second | `comments.created_at` yes (109/109) |
| **Mentioning** (`@user` in a comment or caption) | ✅ indirectly | the mention text, plus the comment or caption `created_at` | exact | no (the text is stored, mentions are not parsed) |
| **Tagging** a user in a post (`usertags`) | ⚠️ no own timestamp | `usertags.in[]` has no time field | approx. = post time (tags are usually set when posting, but can be added later) | the tag yes, a time no |
| **Liking** a post | ❌ no | `likers`, `facepile_top_likers` and `top_likers` carry no time | only bounds: after `taken_at`, before the capture time | bounds yes (`likes.first_seen`), but not exposed as such |
| **Following** | ❌ no | follower/following lists carry no time. `reel_media_seen_timestamp` is the viewer's story-seen time and unrelated. | only bounds: before the capture time | `follows.first_seen` yes |
| **Reposting** | ❓ unknown | no filled repost response captured yet | probably bounds only | – |
| **Liking a comment** | ❌ not captured | only `comment_like_count` | – | count only |

**Short answer:**
- **Exact times:** posting and commenting (including replies and @mentions).
- **Approximate:** tagging, which only inherits the post time.
- **Time windows only:** likes, follows and reposts, and only by combining the post time with *when* the pipeline saw the edge.

Instagram's web API does not expose like or follow times, so no parser change can recover them. The bounds become tight only with repeated captures (section 3.3).

## 2. Problems in the current pipeline that affect timing

1. **Re-observations are lost (bug for time analysis).** The frame hash deliberately ignores `captured_at`. When a later capture returns identical data, stage 1 drops it as a duplicate, so `last_seen` is never moved forward, and "this edge still existed at time T" is lost. Deduplication of *content* is correct, but *sightings* must be recorded separately.
2. **Absence isn't recorded.** To say "this like happened between capture A and capture B", we need to know that the like list was observed *completely* at A and the user was missing. Today only presence is stored.
3. **Timestamp fields aren't stored:** `caption.created_at`, `caption_is_edited`, comment `is_edited`, and media notes `created_at`.
4. **Mixed formats:** media and comments use unix seconds, while `first_seen`/`last_seen` are ISO strings from the HAR. Every query has to convert between them.

## 3. Adjustments

### 3.1 Stage 1 – record sightings (fixes 2.1)
- New table `frame_sightings(frame_id, source_file, source_entry_index, captured_at, PRIMARY KEY(frame_id, source_file, source_entry_index))`.
- In `ingest/pipeline.py`, insert a sighting for **every** candidate frame, including duplicates. Frame rows stay deduplicated as before.
- File-level skipping stays: a file already ingested has its sightings already.
- Bump `INGEST_VERSION`. Existing captures need one `ingest --force` to back-fill sightings. This is cheap: about 20 s for all three files.

### 3.2 Stage 2 – carry sightings along
- Copy the sightings of kept frames into `02_filtered.sqlite` (the same table, filtered to kept frame ids), so stage 3 only reads stage 2.

### 3.3 Stage 3 – time model

**a) Store the missing fields** (`restructure/shapes.py`, `writer.py`, `schema.sql`):
- `media.caption_created_at`, `media.caption_is_edited`
- `comments.is_edited`

**b) Use sightings for first/last seen.** Each edge (`follows`, `likes`, `media_tags`, `related_accounts`, `reposts`) gets `first_seen` = the earliest sighting and `last_seen` = the latest sighting of any frame that contained it. `DatasetWriter._edge` receives the frame's sighting range instead of the single `captured_at`.

**c) List snapshots, which make absence visible (fixes 2.2).** Add a new table:
```sql
CREATE TABLE list_snapshots (
    list_type   TEXT,   -- likers | followers | following | comments | reposts
    owner_id    TEXT,   -- media_pk or user_id the list belongs to
    captured_at TEXT,
    frame_id    TEXT,
    is_first_page INTEGER,  -- request had no cursor
    has_more    INTEGER,    -- has_more / has_next_page / next_max_id present
    item_count  INTEGER,
    PRIMARY KEY (list_type, owner_id, frame_id, captured_at)
);
CREATE TABLE list_snapshot_items (list_type TEXT, owner_id TEXT, captured_at TEXT, user_id TEXT, position INTEGER);
```
- A snapshot is **complete** when the first page and all its following pages (chained by cursor) are present within one capture and the last page has `has_more = false`. This is realistic for small lists (likers under 50, short follower lists) and never for big accounts. `v_coverage` already shows which lists qualify.
- `position` stores the order in which Instagram returned the users. Whether that order reflects recency is **not documented and not verified**: follower lists carry a `follow_ranking_token`, which suggests they are ranked, not chronological. The position is stored so the question can be tested later, and it is not used for bounds.

**d) A unified event view.** This is the main deliverable. `v_events` has one row per action:

| column | meaning |
|---|---|
| `event_type` | post, reel, comment, reply, mention, tag, like, follow, repost |
| `actor_id` | user who acted |
| `target_user_id` / `media_pk` / `comment_pk` | what was acted on |
| `occurred_at` | exact time (ISO UTC) when known, else NULL |
| `earliest` / `latest` | bounds, ISO UTC |
| `precision` | `exact` / `approx` / `bounded` |
| `source` | table/field it came from |

How each event type gets its time:

| event | occurred_at | earliest | latest | precision |
|---|---|---|---|---|
| post/reel | `taken_at` | = | = | exact |
| comment/reply | `comments.created_at` | = | = | exact |
| mention | `created_at` of the containing comment or caption | = | = | exact |
| tag | NULL | `taken_at` | `first_seen` | approx (typically = `taken_at`) |
| like | NULL | `max(taken_at, last complete snapshot without the user)` | `first_seen` | bounded |
| follow | NULL | `last complete snapshot without the follower` (else NULL) | `first_seen` | bounded |
| repost | NULL | `taken_at` of the reposted media | `first_seen` | bounded |

The view normalises all times to ISO 8601 UTC (`datetime(x, 'unixepoch')` for unix values).

**e) Mentions table.** `mentions(source_type, source_pk, media_pk, author_id, mentioned_username, mentioned_user_id, created_at)` is parsed with the regex `@([A-Za-z0-9._]{1,30})` from comment texts and captions, and resolved to user ids via `users.username`, like `top_likers`. The captures show this is common, since replies usually start with `@username`, and it gives **exact-time** user-to-user interactions.

**f) Viewer exclusion** stays unchanged for all new tables.

### 3.4 Export
- CSV/Parquet: add `v_events` and `mentions`.
- GraphML: add a `start` attribute (ISO time or `earliest`) to edges and nodes. Gephi can then play the network as a timeline (dynamic graph).

### 3.5 Tests
- Sightings: the same response in two files gives 1 frame and 2 sightings, and `last_seen` equals the later capture.
- A complete snapshot at T1 without user X, then X at T2, gives a like with `earliest = T1` and `latest = T2`.
- An incomplete snapshot (`has_more = true`) must not produce a lower bound.
- Mention parsing: e-mails and trailing punctuation are handled, unknown usernames are left unresolved, and the viewer is excluded.
- `v_events`: exact rows have `earliest = latest = occurred_at`, and all times are ISO UTC.

## 4. Order of work and effort

| Step | Work | Effort |
|---|---|---|
| 1 | Stage 1 and 2 sightings, re-ingest | 0.5 d |
| 2 | New fields (caption time, edited flags) | 0.25 d |
| 3 | Edge first/last seen from sightings | 0.25 d |
| 4 | Mentions table and resolution | 0.5 d |
| 5 | `v_events` view (exact and approx rows first) | 0.5 d |
| 6 | List snapshots and bounded like/follow rows | 1 d |
| 7 | Export with timeline attributes, docs, tests | 0.5 d |

Steps 1–5 give exact times for posts, comments, replies and mentions, plus approximate times for tags, on the existing captures. Step 6 only pays off with **repeated captures of the same profiles and posts over time**. For capture sessions, revisit the same likers and follower dialogs periodically and scroll small lists to the end.

## 4a. Implementation status (steps 1–5 done)

Implemented as planned, with these changes decided while implementing:
- **No time columns for unavailable actions.** `v_events` has no `earliest`/`latest`/`precision` columns and contains only actions with an exact time: `post`/`reel`/`story`, `caption_edit`, `comment`, `reply` and `mention`. Likes, follows, tags, reposts and coauthoring are left out. Their `first_seen`/`last_seen` remain observation times only.
- **`caption.created_at` is the time of the last edit** when `caption_is_edited = 1`. In the captures, all 177 edited captions have a time later than `taken_at`, by up to about 5 years. Unedited captions are within seconds of `taken_at`, or up to about 18 hours earlier for reels (drafts). This adds the exact event `caption_edit`.
- **Mentions** in unedited captions use `taken_at`, the time the mention became public. Mentions in edited captions or comments get `created_at = NULL`, because the mention may come from the edit.
- Stage 1 also records the viewer's username (`viewers` table), so mentions of the logged-in user are excluded.
- Files ingested with an older `INGEST_VERSION` are re-ingested automatically, with no `--force` needed.

Results on the three captures:
- 1,256 sightings for 814 frames.
- 116 media and 138 follows now have `last_seen` later than `first_seen`.
- 430 mentions, 246 of them resolved to a user id.
- `v_events` holds 1,323 exact events: 476 posts, 361 reels, 177 caption edits, 100 comments, 9 replies and 200 mentions.

Steps 6–7 (list snapshots and timeline export) are not implemented.

## 5. Limits to keep in mind

- Like, follow and repost times can never be exact from the web client, only bounded.
- A like or follow that happened and was undone between two captures is invisible.
- Deleted comments or posts disappear without a trace. `last_seen` only says when something was last seen.
- `taken_at` is the publish time. Scheduled posts and later edits are not visible. `caption_is_edited` only says *that* the caption changed, not when.
