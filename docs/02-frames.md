# 2. Stage 1: frames

`har-analyzer frames` reads the HAR files in `source/` and keeps one thing: the API responses that
carry data, each as a **frame**. A frame is one decoded response plus what identifies the request
(API name, target, page cursor, variables). Output: `data/01_frames.sqlite`.

```
$ har-analyzer frames source/day1.har
day1.har: 23 entries, 4 prefiltered, 19 candidates, 18 new frames, 0 duplicates,
          1 without usable body, 1 new media segments, viewer=900000000001
```

![What stage 1 removes](figures/ingest-funnel.svg)

## Step 1: the prefilter

Before any body is decoded, an entry is kept only if

* the method is GET or POST,
* the host is `www.instagram.com`, `i.instagram.com` or `instagram.com`,
* the path does not start with a known noise prefix (`/ajax/`, `/static/`, `/rsrc.php/`, login, logging, …),
* the content is not an image, video, audio, font or stylesheet, and
* the body is not empty.

In day 1 this removes the image on the CDN, the script from `static.cdninstagram.com` and the
`/ajax/bz` logging call. These checks are cheap and remove most of a real capture (images and video).

**Media bodies** are the one exception that is looked at: an image or video body on the CDN is
written to the *media index* (`media_segments`: file, byte range, HAR entry) instead of being
thrown away. The day-1 entry with the base64 JPEG of `GSFPOST0001` ends up there; chapter 8 shows
how `media --from-har` turns it back into a file.

## Step 2: decoding

A body can arrive in several forms. The example has one of each:

| Form | Example in the dataset | What happens |
|---|---|---|
| base64 | gsf_main's posts grid (day 1) | decoded first |
| `for (;;);` prefix | likers of `GSFREEL0002` (day 2) | the anti-hijacking prefix is cut off |
| several JSON parts (NDJSON, `@defer`) | comments of `GSFREEL0002` (day 2) | later parts are merged into the first one at their `path` |
| HTML page | `/p/GSFPOST0001/` (day 2) | the results embedded in `<script data-sjs>` become frames of their own |
| not JSON | `topsearch` answered "Please wait a few minutes…" | counted as *without usable body*, nothing stored |

The NDJSON case in detail – the second part names where it belongs:

```json
{"data": {"xdt_api__v1__media__media_id__comments__connection": {"edges": [ …, {"node": {"pk": "…07", "comment_like_count": 0, …}}, … ]}}}
{"path": ["xdt_api__v1__media__media_id__comments__connection", "edges", 2, "node"], "data": {"comment_like_count": 7}}
```

After merging, gina's comment (the third edge) has 7 likes – and that is what the dataset stores.

## Step 3: what is the request about?

Every frame gets a kind, a name, a target and a cursor. Numbers in REST paths become `{id}`, so all
follower lists share one name:

| Request | kind | API name | target | cursor |
|---|---|---|---|---|
| GraphQL `PolarisProfilePageContentQuery`, variables `{"id": "100000000001"}` | graphql | PolarisProfilePageContentQuery | 100000000001 | – |
| `/api/v1/friendships/100000000001/followers/?count=12&max_id=12` | rest | /api/v1/friendships/{id}/followers/ | 100000000001 | 12 |
| `/api/v1/media/3000…001/comments/1800…01/child_comments/` | rest | /api/v1/media/{id}/comments/{id}/child_comments/ | 3000…001 | – |
| HTML `/p/GSFPOST0001/` | html_preload | html:xdt_api__v1__media__shortcode__web_info | GSFPOST0001 | – |

The two pages of gsf_main's follower list differ only in the cursor, so they are two frames.

## Step 4: one frame per content

The likers of `GSFPOST0001` were captured on both days. The two responses are not byte-identical:

| | day 1 | day 2 |
|---|---|---|
| users | anna, ben, cara, dan, me_viewer | the same |
| `"status"` | `"ok"` | `"OK"` |
| `"extensions"` | `{"is_final": true}` | `{"is_final": false}` |
| profile picture URL | `…/anna_pic.jpg?stp=s150x150&…&oh=D1&oe=…` | `…&oh=D2&oe=…` |

Before hashing, stage 1 removes what changes on every fetch without carrying data: tokens and
counters in the request variables (`fb_dtsg`, `__req`, …), keys like `status`, `extensions` or
tracking tokens in the response, and the signature part of CDN URLs. What remains is identical, so
both get the same frame id:

```
day2.har: 15 entries, 0 prefiltered, 15 candidates, 14 new frames, 1 duplicates, …
```

The frame is stored once, with two **sightings** (2026-09-03 09:00:11 and 2026-09-05 09:00:13).
Stage 3 turns the sightings into `first_seen` / `last_seen` of the four likes.

## Running it again

A file is identified by the hash of its bytes. Running `frames` again skips both files:

```
$ har-analyzer frames
day1.har already ingested – skipped (use --force to re-ingest)
day2.har already ingested – skipped (use --force to re-ingest)
Stage 1 done: 32 frames
```

Because a frame is "insert if new", the result never depends on the order in which files arrive.

## The viewer

The logged-in account is read from the `ds_user_id` cookie of each request (`900000000001`) and,
where a response contains a viewer block, its username (`me_viewer`). Only these two values are
kept – in the table `viewers` – so that the viewer can be excluded later. **No cookies or headers
are stored.**
