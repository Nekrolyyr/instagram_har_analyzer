# 4. Stage 3: the dataset

`har-analyzer restructure` reads the kept frames and builds `data/03_dataset.sqlite`: accounts,
posts and comments, and the edges between them. It **always rebuilds the whole file**, so the
dataset depends only on the kept frames and the whitelist – never on the order in which captures
arrived. (`har-analyzer ingest` runs stages 1–3 in one go.)

```
$ har-analyzer ingest
…
Whitelist post_whitelist.txt (2 accounts): kept 3 media, dropped 1 media, 1 comments, 1 likes
Processed 23 frames; top_likers resolved=1 unresolved=1; mentions=6 (resolved 3); skipped viewer edges=3
Stage 3 done: users=13, media=3, comments=10, follows=9, likes=16, reposts=0, media_authors=4,
              media_tags=1, media_resources=1, related_accounts=0, mentions=6, unresolved_usernames=1,
              extract_errors=0
```

## What is in it

| Table | In the example | Notes |
|---|---|---|
| `users` | 13 accounts | the viewer, the stranger from the home feed and the suggested account are not there |
| `username_history` | 14 names | gsf_italia has two: `gsf_italy` (day 1) and `gsf_italia` (day 2) |
| `media` | 3 posts | `GSFPOST0001` (post), `GSFREEL0002` (reel), `NEWSCOLLAB3` (post); `NEWSSOLO004` was removed by the whitelist |
| `comments` | 10 | 9 top-level comments and dan's reply to anna |
| `follows` | 9 | follower → followee |
| `likes` | 16 | 4 on GSFPOST0001, 4 on GSFREEL0002, 8 on NEWSCOLLAB3 |
| `media_authors` | 4 | three owners and gsf_main as co-author of NEWSCOLLAB3 |
| `media_tags` | 1 | cara is tagged in GSFPOST0001 |
| `media_resources` | 1 | the image file of GSFPOST0001 (used by `media`) |
| `mentions` | 6 | `@name` in comments and captions, see below |
| `reposts`, `related_accounts` | 0 | no reposts captured; suggested accounts are switched off |
| `unresolved_usernames` | 1 | `ghost_user`, see below |
| `extract_errors` | 0 | a frame an extractor could not read would be listed here |

Views: `v_profile` and `v_media` (one row per account / post with its id lists as JSON),
`v_coverage` and `v_events` (below).

`profile_fetched = 1` marks the 5 accounts whose full profile header (with follower count) was
captured: gsf_main, gsf_italia, daily_news, and anna and elio through their hover cards. The other 8
were only seen inside lists, which is the normal case for most accounts.

## Reading objects by their shape

Instagram returns the same kinds of objects – an account, a post, a comment – inside many different
queries. The extractors do not follow fixed paths through each response. They walk through it and
pick every part that *looks like* an account (has an id and a username), a post (has a shortcode) or
a comment (has text and an author). The rule that kept a frame in stage 2 decides what the objects
mean: an account in a `FOLLOWERS` frame is a follower of the target, the same account in a `LIKERS`
frame liked the target post.

Frames are processed in a fixed order: profiles first, then posts, then everything that refers to
them, so that a comment frame that names its post by shortcode can find it.

## The newest capture wins – but a gap never erases a value

gsf_main's profile was captured twice:

| Field | day 1 (2026-09-03) | day 2 (2026-09-05) | stored |
|---|---|---|---|
| follower_count | 49 000 | 50 000 | **50 000** (newer) |
| biography | "Official account. Boats to Gaza." | *(missing)* | **"Official account. Boats to Gaza."** |
| first_seen / last_seen | | | 2026-09-03 09:00:04 / 2026-09-05 09:00:14 |

The like count of `GSFPOST0001` was 120 in the day-1 posts grid and 150 on the day-2 post page:
stored is 150. The rule is per field: the newest non-empty value wins. Because "newest" is decided by
the capture time and not by the processing order, the result is the same whatever the order.

Edges are collected, never overwritten: the follow `anna → gsf_main` appears in gsf_main's follower
list *and* in anna's following list, and is stored once. The likes of GSFPOST0001 were seen on both
days, so each has `first_seen` 2026-09-03 and `last_seen` 2026-09-05.

## The viewer disappears

`me_viewer` is in gsf_main's follower list, among the likers of GSFPOST0001 and wrote a comment
("nice trip"). None of it is in the dataset – the log counts `skipped viewer edges=3`. ben's comment
"👏🙏 @me_viewer" is kept, but `@me_viewer` does not become a mention.

## Likes known only by username

Post grids sometimes list a few likers by username only (`top_likers`). `NEWSSOLO004` has
`["anna", "ghost_user"]`. After all frames are read, the names are looked up: anna becomes a like
(`top_likers resolved=1`), `ghost_user` is not in the dataset and goes to `unresolved_usernames`
(`unresolved=1`) – it is never guessed. (anna's like is then removed again together with
NEWSSOLO004 by the whitelist.)

## The post whitelist

`post_whitelist.txt` lists the accounts whose posts are studied. A post is kept if its owner **or
any co-author** is on the list; comments, likes, tags and authors of all other posts go with them.

![What the whitelist keeps](figures/whitelist.svg)

* `gsf_italy` is the *old* name in the file. It still matches, through `username_history`.
* `NEWSCOLLAB3` belongs to daily_news but is kept because gsf_main is its co-author.
* Accounts and follow edges are never filtered: the follow graph is the context for every analysis.

Changing the list only needs `har-analyzer restructure`, not a new ingest.
`restructure --no-whitelist` builds the unfiltered dataset (4 posts, 11 comments, 17 likes).
`restructure --suggest-whitelist` proposes accounts by name ("sumud", "flotilla"):

```
gsf_main                         # Global Sumud Flotilla, verified, 1 posts, 50000 followers, already listed
gsf_italia                       # Global Sumud Flotilla Italia, 1 posts, 12000 followers
```

(gsf_italia is not marked "already listed": the suggestion compares the current names only.)

## Mentions

Every `@name` in a comment or caption becomes a row in `mentions`:

| Where | Author | Mentions | Known account? | Time |
|---|---|---|---|---|
| caption of GSFPOST0001: "…Follow @gsf_italia. Press: press@gsf.example" | gsf_main | gsf_italia | yes | 2026-09-01 08:00 (publish time) |
| caption of GSFREEL0002: "Siamo in mare! Write to @foreign_ministry" | gsf_italia | foreign_ministry | no | **none – the caption was edited** |
| dan's reply "@anna 🙏" | dan | anna | yes | 2026-09-01 11:00 |
| fede "@foreign_ministry" | fede | foreign_ministry | no | 2026-09-02 19:30 |
| ugo "Shame on the government … @foreign_ministry" | ugo | foreign_ministry | no | 2026-09-02 20:30 |
| elio "🙏 @gina" (edited) | elio | gina | yes | **none – the comment was edited** |

* `press@gsf.example` is an e-mail address, not a mention; the full stop after `@gsf_italia.` is not
  part of the name.
* A mention in an **edited** text gets no time: it may have been added by the edit.
* An unknown name is kept with an empty `mentioned_user_id`.

## Two kinds of time

| Kind | Columns | Meaning |
|---|---|---|
| **action time** | `media.taken_at`, `comments.created_at`, `mentions.created_at`, `media.caption_created_at` | when the user did it, according to Instagram |
| **observation time** | `first_seen`, `last_seen` | when a capture contained the row – says nothing about when it happened |

Likes, follows, tags and co-authorship have **no** action time. `v_events` therefore lists only
what has one – in the example 18 events:

| event_type | count | from |
|---|---|---|
| post / reel | 2 / 1 | publish time of the three posts |
| caption_edit | 1 | GSFREEL0002, edited at 19:15 |
| comment | 9 | the top-level comments (actor → owner of the post) |
| reply | 1 | dan → anna |
| mention | 4 | the four mentions with a time |

## Coverage

A list is only as complete as what was scrolled through. `v_coverage` compares what was collected
with what Instagram reports:

| Account / post | Relation | Instagram says | Collected |
|---|---|---|---|
| gsf_main | followers | 50 000 | 4 |
| gsf_italia | followers | 12 000 | 4 |
| GSFPOST0001 | likes | 150 | 4 |
| GSFPOST0001 | comments | 5 | 4 (the viewer's comment is excluded) |
| GSFREEL0002 | comments | 6 | 6 |
| NEWSCOLLAB3 | likes | 800 | 8 |

Every absolute number in an analysis has to be read together with these ratios.
