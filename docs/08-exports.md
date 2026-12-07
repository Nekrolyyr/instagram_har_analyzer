# 8. Exports and checks

## Tables: CSV and Parquet

```
$ har-analyzer export --format csv
Exported 14 file(s) to data/export/csv
```

One file per table (`users`, `media`, `comments`, `follows`, `likes`, `reposts`, `media_authors`,
`media_tags`, `related_accounts`, `mentions`) and per view (`v_profile`, `v_media`, `v_coverage`,
`v_events`). `--format parquet` writes the same 14 tables as Parquet (needs `pip install -e .[export]`).

### Pseudonymised

```
$ har-analyzer export --format csv --pseudonymize --out data/export/csv_pseudo
Exported 11 file(s) to data/export/csv_pseudo (pseudonymized)
```

User ids and usernames become salted hashes (in `follows.csv`, gsf_main's id appears as a 16-digit
hex string such as `3759145c6c037cec`), and full names, biographies and external links are dropped. The three views that hold lists of ids
inside JSON (`v_profile`, `v_media`, `v_coverage`) are left out – they cannot be hashed column by
column. The salt is new for every export: the hashes are consistent *within* one export (the graph
structure survives) but cannot be linked across exports.

A pseudonymised export is **not anonymous**: comment texts and media ids are kept, and a comment
can be searched for.

## One graph: GraphML

```
$ har-analyzer export --format graphml
```

writes `instagram.graphml` (opens in Gephi, yEd, networkx): accounts and posts as nodes, one edge
type per relation. In the example: 16 nodes (13 accounts, 3 posts) and 39 edges –

| relation | from → to | edges |
|---|---|---|
| follows | account → account | 9 |
| likes | account → post | 16 |
| comments | account → post, weight = number of comments | 9 (elio's two comments on the reel are one edge with weight 2) |
| authored | account → post | 4 |
| tagged | post → account | 1 |

## The comment graph

`analyze export-graph` writes a second graph for looking at comment sentiment: posts in the middle,
one edge per comment from its author, `weight` = sentiment, plus the follow edges between the
commenters.

```
Comment graph: 2 posts, 8 users, 10 comment edges (10 rated, 0 unrated), 0 follows edges
```

`--aggregate` merges a user's comments on one post into one edge (mean sentiment, count): 9 edges.
Weights can be negative (troll: −5), so Gephi layouts that need positive weights must use another
attribute; colour by `sentiment` instead.

## Media files from the HAR

`har-analyzer media` saves the image or video of every post. Normally it opens each post page to
get fresh file addresses (the captured ones expire after a day or two). The offline part is
`--from-har`: rebuild the files from the bodies indexed in stage 1.

```
$ har-analyzer media --no-direct --no-browser --from-har
3 posts selected
[1/1] reading 1 media segments from day1.har
2026-09-01_GSFPOST0001.jpg: rebuilt from the HAR
Media done: har=1, missing=2 – details in data/media/downloads.csv
```

The file `data/media/gsf_main/2026-09-01_GSFPOST0001.jpg` is byte-identical to the image in
`day1.har`. `downloads.csv` says why the other two are missing:

| post | status | note |
|---|---|---|
| GSFPOST0001 | har | `gsf_main/2026-09-01_GSFPOST0001.jpg` |
| GSFREEL0002 | missing | HAR: image not in the HAR (Network Logger keeps no image bodies) |
| NEWSCOLLAB3 | missing | HAR: image not in the HAR (Network Logger keeps no image bodies) |

Reels are video and audio tracks in separate pieces; with ffmpeg installed they are joined into one
`.mp4`. A video is only in the HAR if it was played during the capture (`--partial` keeps a partly
played one).

## The viewer bundle

`export --format viewer` writes `data/export/viewer/network.netview`, a single SQLite file for the
*netview* 3D web viewer, with the layout already computed. It uses the latest communities run (or
`--community-run ID`, or `--run-communities`).

```
$ har-analyzer export --format viewer
Anonymising 11 accounts with fewer than 10000 followers
User graph: 13 users, 23 linked pairs
Absorption: 12 visible nodes, 1 leaves absorbed
3 communities (run #5, 2 named by the LLM) with 10 of 12 visible nodes
Sentiment: 10 rated comments (prompt f23ab834f6e47c1c), 1 community pairs with >= 5 comments
…
Media files: 1 of 3 posts, 1 files (1 written) in data/export/viewer/media
Viewer bundle written to … (0.2 MB, 12 nodes, 22 edges, 3 communities, 3 media, 2s)
```

### The user graph

Posts are not nodes in the viewer. Every interaction becomes a link between two accounts: a like or
comment links the user to the owner of the post, a reply to the author of the parent comment, a
mention to the mentioned account, a tag and a co-authorship to the owner. The example has 23 linked
pairs (8 fan–owner pairs, 8 fan–daily_news pairs from NEWSCOLLAB3, troll with both studied
accounts, dan–anna, elio–gina, gsf_main–gsf_italia, gsf_main–daily_news and zoe–ben).

**Absorption:** an account with exactly one link is drawn inside its neighbour. zoe goes into ben
(ben's node gets bigger), so 12 of 13 accounts are visible with 22 links. Studied accounts and
accounts above `influencer_min` (10 000 followers) are never absorbed.

### Communities in the viewer

| Viewer community | Members | Name |
|---|---|---|
| 0 | anna, ben, cara, dan (+ zoe inside ben) | Genoa Sailing Club |
| 1 | elio, fede, gina, ugo | Palermo Choir |
| 2 | gsf_main, gsf_italia | "Source accounts": studied accounts that are in no community |

Unclustered: daily_news and troll. Communities with fewer than `min_community_size` visible members
are dissolved. The sentiment between communities needs at least `sentiment_min_n` = 5 comments per
pair: only piazza → source accounts qualifies (the five piazza comments on gsf_italia's reel, mean
+4.6); the harbour fans wrote only 2 top-level comments on gsf_main's post.

### Anonymisation

The bundle is meant to be shown to others, so by default every account with fewer than 10 000
followers – or an unknown count – loses its identity:

| Account | In the bundle |
|---|---|
| gsf_main (50 000), gsf_italia (12 000) | unchanged: name, full name, biography |
| anna (120) | `u_7bc302d52b`, no full name, no biography |
| daily_news (9 000) | `u_2668337dc1` |
| ben, cara, … (count unknown) | `u_6538bffc16`, `u_a15882b027`, … |
| NEWSCOLLAB3 (an author is hidden) | media id `m_e35ffcbc581fec2f`, no shortcode |

Mentions inside texts are replaced the same way: dan's "@anna 🙏" becomes "@u_7bc302d52b 🙏", and
ben's "@me_viewer" – an account not in the dataset – becomes "@u_e085a95303". The hashes use the salt
in `data/viewer_anonymize.salt`, so they stay the same across exports (keep that file private).
Names written without `@` and thumbnails are not changed (`--no-thumbnails`, `--no-text` leave
thumbnails or texts out). `--no-anonymize` turns this off; `--pseudonymize` hashes every account.

### Media in the bundle

The rebuilt image becomes the thumbnail of GSFPOST0001 and is linked next to the bundle as
`media/3000000000000000001_0.jpg` – named by media id, so no username appears in a path.

## The regression check

The dataset is rebuilt from scratch every time, so a broken extractor would silently lose data.
`har-analyzer check` compares the table sizes with `data/baseline.json`:

* the first run writes the baseline;
* later runs **fail when a data table shrinks or `extract_errors` grows**; growth is fine
  (`unresolved_usernames` is only reported);
* `check --update` accepts the current sizes as the new baseline.

```
$ har-analyzer check                      # after adding day 2
users                       8 ->     13
media                       1 ->      3
…
Regression check passed
```

The walkthrough provokes a failure on purpose: baseline taken from the dataset **without** the
whitelist, then the whitelist applied again.

```
$ har-analyzer restructure --no-whitelist && har-analyzer check --update
$ har-analyzer restructure
$ har-analyzer check
WARNING media                       4 ->      3
WARNING comments                   11 ->     10
WARNING likes                      17 ->     16
WARNING media_authors               5 ->      4
Regression check FAILED                   (exit code 1)
$ har-analyzer check --update             # the reduction was intended
```
