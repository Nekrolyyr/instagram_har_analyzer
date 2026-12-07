# Instagram HAR Analyzer

Turns browser network captures (`.har`) of Instagram sessions into a browsable SQLite dataset
of profiles, posts/reels, comments, likes, follows and related accounts. The spec is in
[APPLICATION.md](APPLICATION.md) and the design in [IMPLEMENTATION_PLAN.md](IMPLEMENTATION_PLAN.md).
How every stage works, shown step by step on a small synthetic dataset, is in [docs/](docs/README.md).

## Setup

```bash
python -m venv .venv
.venv/Scripts/python -m pip install -e ".[dev]"          # add ,export for Parquet, ,analysis for communities
```

## Usage

Put the captures in `source/` and run:

```bash
har-analyzer ingest                      # = frames + filter + restructure
```

Or run the stages one by one:

| Command | Output | Notes |
|---|---|---|
| `har-analyzer frames [files…] [--force]` | `data/01_frames.sqlite` | Incremental. Files and frames already ingested are skipped. |
| `har-analyzer filter [--rebuild] [--report-unknown [--samples]]` | `data/02_filtered.sqlite` | Incremental. Use `--rebuild` after changing rules. |
| `har-analyzer restructure [--no-whitelist] [--suggest-whitelist]` | `data/03_dataset.sqlite` | Always a full, deterministic rebuild. Keeps only posts by the accounts in `post_whitelist.txt` (see below). |
| `har-analyzer export --format csv\|parquet\|graphml [--pseudonymize]` | `data/export/<format>/` | GraphML opens in Gephi, networkx, yEd and similar tools. |
| `har-analyzer export --format viewer [--community-run ID \| --run-communities] [--reuse-layout FILE] [--anonymize-below N \| --no-anonymize] [--pseudonymize] [--no-text] [--no-thumbnails] [--no-media-files]` | `data/export/viewer/network.netview` (+ `media/`) | Precomputed 3D network for the netview web app, see [Viewer bundle](#viewer-bundle). Accounts with fewer than 10 000 followers are anonymised by default. The downloaded media (`har-analyzer media`) go into `media/` next to the bundle as hard links (copies across drives), named `<media id>_<item>.<ext>` so no username or shortcode is in a path; separate video and audio tracks are merged with ffmpeg. |
| `har-analyzer inspect rules\|unknown` | stdout | Shows the filter decisions per rule, or the calls that no rule matched. |
| `har-analyzer targets [--limit N] [--min-score N] [--skip-private] [--need profile\|follows] [--posts PAGES] [--followers PAGES] [--following PAGES] [--randomized] [--reshuffle]` | `data/targets.json` | Users without a full profile (`profile_fetched = 0`), ranked by how often they appear in the dataset, plus the newest captured `doc_id`/variables per profile query. `--randomized` uses a random order weighted by score instead; `--reshuffle` only reorders the targets already in the file without querying the database. See [PROFILE_ENRICHMENT_PLAN.md](PROFILE_ENRICHMENT_PLAN.md). |
| `har-analyzer analyze comments\|communities\|activation\|report …` | `data/04_analysis.sqlite` | Analyses on the dataset, see [Analysis](#analysis-data04_analysissqlite). |
| `har-analyzer media [--code …] [--owner …] [--kind …] [--with-comments] [--limit N] [--max-posts N] [--no-direct] [--no-browser] [--from-har [--partial]] [--ffmpeg PATH]` | `data/media/<owner>/` | Saves the images and videos of the dataset's posts, see [Media files](#media-files). `ingest --media` runs it after the stages. |
| `har-analyzer check [--update]` | `data/baseline.json` | Regression check on your real data. The first run writes the baseline. Later runs fail when a table shrinks or errors grow. |

The filter logs a **doc_id drift** warning when a known GraphQL query arrives with a new
`doc_id`. That means Instagram deployed a new version of the query, so check that its
extractor still produces data.

(`python -m har_analyzer …` works the same.)

### Post whitelist (official GSF accounts)

If `post_whitelist.txt` exists in the project root, `restructure` (and therefore `ingest`) keeps only
posts whose owner or a co-author is listed, together with their comments, likes, reposts and tags.
Users, follows and related accounts are always kept. The file has one username per line, `#` starts a
comment, and renamed accounts match by their old name as well. Changing the list only needs
`har-analyzer restructure`, not a new ingest.

```bash
har-analyzer restructure --suggest-whitelist > post_whitelist.txt   # candidates by name – review!
har-analyzer restructure                                            # apply it
har-analyzer check --update                                         # the dataset shrinks once
```

`--no-whitelist` builds the unfiltered dataset. `build_info` records the whitelist hash and the
dropped counts.

## Pipeline

1. **Ingest** streams HAR entries with `ijson`. A pre-filter drops media, static assets,
   logging/tracking and session calls. Bodies are decoded (base64, `for (;;);`, NDJSON), and
   GraphQL, REST and HTML-preloaded payloads are classified into *frames*. Each frame's id is
   a hash over the normalised request and response, so identical data from different captures
   is stored only once. Cookies and headers are never stored.
2. **Filter** applies labelled keep/drop rules (`src/har_analyzer/filter/rules/`). Drop rules
   are evaluated first, and the first matching rule wins. Responses that are empty or errors are
   dropped even when a keep rule matches.
3. **Restructure** parses the object shapes (`XDTUserDict`, `XDTMediaDict`, `XDTCommentDict`)
   into nodes and edges. For scalar attributes the newest capture wins. The logged-in user is
   excluded everywhere.

### Adding or changing a filter rule

1. Run `har-analyzer inspect unknown --samples` to see which calls are not covered.
2. Add a `keep(...)` or `drop(...)` line to the matching module in `filter/rules/`.
3. For a new keep rule, register an extractor for its `id` in `restructure/extractors/__init__.py`.
   Most media or user lists can reuse `extract_media` or `extract_related`.
4. Run `har-analyzer filter --rebuild`, then `har-analyzer restructure`.

## Profile enrichment

Most users in the dataset were only seen in lists (likers, followers, comments), so their full
profile (`profile_fetched = 0`) is missing. The collector fetches it from your logged-in browser:

1. `har-analyzer targets --limit 300 --posts 1` writes `data/targets.json`. It lists the most
   relevant users without a profile, plus the newest captured `doc_id`s of the profile queries.
2. In a logged-in `www.instagram.com` tab (Firefox Dev Edition), open the console (F12) and paste
   [`collector/ig_profile_collector.js`](collector/ig_profile_collector.js). In the panel, pick
   `data/targets.json`, click **Test 1** first, then **Start**.
3. The collector saves `network-log-<time>_USER-collector.har` every 100 users and when it stops.
   Move the files into `source/` and run `har-analyzer ingest`.
4. Run `targets` again for the next batch. Users fetched in the meantime drop out of the list.

Per user it sends `PolarisProfilePageContentQuery` and, for visible accounts, one or more
`PolarisProfilePostsQuery` pages plus follower and following list pages
(`/api/v1/friendships/{id}/followers|following/`, 12 users each; `targets --followers N --following N`,
default 1, or the "pages per user" fields in the panel). It waits 500 ms between users (`targets --delay-ms`, or the field in the panel) and takes a long break every
100 users. It stops immediately on a rate limit, a checkpoint or a logout. The HAR files it writes
contain no session tokens. Automated requests go against Instagram's terms of use and can get the
account blocked, so keep the runs small. If a query starts failing, record a new manual `_USER`
capture, ingest it and run `targets` again to pick up the new `doc_id`s. Details are in
[PROFILE_ENRICHMENT_PLAN.md](PROFILE_ENRICHMENT_PLAN.md).

## Follow lists via browser automation

`har-analyzer browse` drives your running Firefox Developer Edition. For each target it opens
the profile, opens the follower list and scrolls it until about 100 users have been seen, closes
it, and does the same for the "gefolgt" list. The **Network Logger** extension records everything,
so the command writes no HAR itself. Details: [BROWSER_AUTOMATION_PLAN.md](BROWSER_AUTOMATION_PLAN.md).

1. `pip install -e .[automation]` (Selenium; geckodriver is downloaded automatically).
2. `har-analyzer targets --need follows --limit 100` lists users whose follow lists were never captured.
3. Close Firefox Developer Edition, then start it with
   `"C:\Program Files\Firefox Developer Edition\firefox.exe" -marionette`. In `about:config`, set
   `media.autoplay.default` to `5` to keep video out of the HAR. Start Network Logger.
4. `har-analyzer browse --dry-run --limit 5` checks profile detection without opening lists. Then
   run `har-analyzer browse`. It works in its own tab; leave that tab alone and keep the window visible.
5. It runs unattended: no prompts and no long breaks, only short pauses between steps and profiles.
   Windows is kept awake (no sleep, display stays on) until the run ends; `--allow-sleep` turns
   this off. Afterwards save the Network Logger HAR, move it into `source/` and run `har-analyzer ingest`.

A list stops at about the target (`--followers` / `--following`, default 100), at the profile's
count, at the "Vorschläge für dich" section, when nothing loads any more (large accounts show
only part of their list) or after 40 scroll steps / 3 minutes. Private and missing profiles are
skipped. A logout, checkpoint or "Versuche es später noch einmal" message stops the run.
`data/browse_progress.json` records every visited profile with its counts and stop reasons;
profiles marked done, private or not found are not visited again (delete the file to start over)
and are removed from the target file at the end of every run (not with `--dry-run`); profiles
that hit an error stay in it and are retried.
The command does not close Firefox. Firefox reports itself as automated while Marionette is on,
and automated browsing goes against Instagram's terms of use, so keep runs small.

## Media files

`har-analyzer media` saves the image or video of every post in the `media` table (carousels: one
file per item) as `data/media/<owner>/<date>_<code>[_<n>].<ext>`. `--with-comments` limits it to posts
whose comments were captured. `downloads.csv` there lists the
post URL, the result and the reason for every missing file. Files that already exist are skipped.
Each post is opened by its page URL `https://www.instagram.com/<owner username>/<p|reel>/<code>/`
to get current CDN URLs (the captured ones expire one to two days after the capture):

1. **Direct:** the page is requested without a browser. Instagram mostly sends logged-out
   requests a page without the media; after 5 such pages this step is skipped for the run.
2. **Browser** (`media/capture.py`): the remaining posts are opened in the logged-in Firefox
   Developer Edition via Selenium, as for `browse` (start it with `-marionette`; only one
   automation can be attached, so not while `browse` runs). On each page it asks for
   `/api/v1/media/<media_pk>/info/` like the web app does, else uses the media JSON in the page,
   and downloads the files from the CDN. It waits 3–8 s between posts, opens at most
   `--max-posts` (default 200) per run and stops on a logout, checkpoint or block.
3. **HAR** (`--from-har`): what is still missing is rebuilt from the HAR files. During `ingest`
   the media converter (`ingest/media_index.py`) indexes every image/video body by file, byte
   range and entry (`media_segments` in `01_frames.sqlite`); Network Logger keeps no image bodies
   and only videos that were played, `--partial` also saves partly played ones.
   `ingest --media` runs steps 1 and 3 (no browser).

Reels are DASH streams with separate video and audio tracks. With [ffmpeg](https://ffmpeg.org) on
PATH (`winget install Gyan.FFmpeg`) or `--ffmpeg PATH` both are muxed into one `.mp4`; otherwise
the video is saved without sound plus `<name>.audio.m4a`. Automated browsing goes against
Instagram's terms of use, so keep the runs small.

## Dataset (`data/03_dataset.sqlite`)

| Table | Content |
|---|---|
| `users` | Profile data. `profile_fetched = 1` means the full header with counts was captured. |
| `username_history` | Every username seen for a user id. |
| `media` | Posts, reels and carousels with counts, caption and location. |
| `comments` | Comments and replies (`parent_comment_pk`). |
| `follows` | Directed edges `follower_id → followee_id`, taken from both follower and following lists. |
| `likes` | Likes, with `source` = `likers`, `facepile` or `top_likers`. |
| `reposts` | Who reposted what, from a profile's Reposts tab. In the captures so far Instagram returned no visible reposts, so the table is empty. |
| `media_authors` | Owner and coauthors of each media. |
| `media_tags` | Users tagged in a media. |
| `related_accounts` | Accounts Instagram suggests as related to a profile. The rule is currently switched to drop, so the table is empty. |
| `mentions` | `@username` mentions in comments and captions, with author, mentioned user (if known) and time. |
| `unresolved_usernames`, `extract_errors`, `build_info` | Bookkeeping. |

Views:
- `v_profile`: one row per user with JSON arrays `follower_ids`, `follows_ids`, `repost_media_ids` and `media_ids`.
- `v_media`: one row per media with `author_ids`, `like_user_ids`, `comments`, `comment_user_ids` and `repost_user_ids`.
- `v_coverage`: how many followers, following, likes or comments were collected compared with the count Instagram reports.
- `v_events`: one row per action **with an exact time from Instagram's data** (see below).

The lists are only as complete as what was scrolled through in the browser. Check `v_coverage`
before interpreting absolute numbers.

### Times

There are two kinds of time in the dataset. Don't mix them up:

| Kind | Columns | Meaning |
|---|---|---|
| **Action time** | `media.taken_at`, `media.caption_created_at`, `comments.created_at`, `mentions.created_at` (unix seconds, UTC); `v_events.occurred_at` (ISO UTC) | When the user did it, according to Instagram. |
| **Observation time** | `first_seen`, `last_seen` (ISO UTC) | The first and last capture in which the pipeline saw the row. This says nothing about when the action happened. |

`v_events` contains:

| event_type | actor → target | time |
|---|---|---|
| `post`, `reel`, `story` | owner | `taken_at` (publish time) |
| `caption_edit` | owner | `caption_created_at`. When `caption_is_edited = 1`, Instagram reports the time of the **last** edit there. |
| `comment` | commenter → media owner | `comments.created_at` |
| `reply` | replier → parent comment author (NULL if the parent wasn't captured) | `comments.created_at` |
| `mention` | author → mentioned user (NULL if unknown) | time of the comment, or publish time of the media for captions |

The view deliberately leaves out **likes, follows, tags, reposts and coauthoring**. Instagram
doesn't include a time for these, so they only appear as edges without an action time. Mentions
in *edited* captions or comments are kept in `mentions` with `created_at = NULL`, because the
mention may have been added by the edit.

### Example queries

```sql
-- Most active commenters
SELECT u.username, COUNT(*) AS comments
FROM comments c JOIN users u USING (user_id)
GROUP BY u.user_id ORDER BY comments DESC LIMIT 10;

-- Profile pairs with shared followers (audience overlap)
SELECT a.username, b.username, COUNT(*) AS shared_followers
FROM follows f1
JOIN follows f2 ON f1.follower_id = f2.follower_id AND f1.followee_id < f2.followee_id
JOIN users a ON a.user_id = f1.followee_id
JOIN users b ON b.user_id = f2.followee_id
GROUP BY 1, 2 ORDER BY 3 DESC LIMIT 10;

-- Co-liker network (users liking the same media)
SELECT l1.user_id AS a, l2.user_id AS b, COUNT(*) AS co_liked
FROM likes l1 JOIN likes l2 ON l1.media_pk = l2.media_pk AND l1.user_id < l2.user_id
GROUP BY 1, 2 HAVING co_liked > 1 ORDER BY 3 DESC;

-- Collaboration network (coauthored posts)
SELECT u.username, COUNT(*) AS coauthored
FROM media_authors a JOIN users u USING (user_id)
WHERE a.role = 'coauthor' GROUP BY 1 ORDER BY 2 DESC;

-- Timeline of exact actions per day and type
SELECT substr(occurred_at, 1, 10) AS day, event_type, COUNT(*)
FROM v_events GROUP BY 1, 2 ORDER BY 1;

-- Reply / mention interactions between users, in time order
SELECT occurred_at, event_type, a.username AS actor, t.username AS target
FROM v_events e JOIN users a ON a.user_id = e.actor_id LEFT JOIN users t ON t.user_id = e.target_user_id
WHERE event_type IN ('reply', 'mention', 'comment') ORDER BY occurred_at;

-- Collection completeness
SELECT label, relation, expected, collected, ROUND(100.0 * collected / expected, 1) AS pct
FROM v_coverage WHERE expected > 0 ORDER BY pct DESC;
```

From Python: `pandas.read_sql("SELECT * FROM v_media", sqlite3.connect("data/03_dataset.sqlite"))`.

## Analysis (`data/04_analysis.sqlite`)

`har-analyzer analyze` runs analyses on the dataset and stores the results in a separate database.
Unlike `03_dataset.sqlite` it is never rebuilt, so results from repeated runs accumulate.
The dataset is attached read-only as `ds`, so results can be joined directly, e.g.
`SELECT c.text, s.* FROM v_comment_scores s JOIN ds.comments c USING (comment_pk)`.
Settings and prompts live in `analysis.toml` in the project root (all keys optional;
`analyze comments --write-config` writes the documented defaults). The design is in
[ANALYSIS_PLAN.md](ANALYSIS_PLAN.md).

| Command | What it does |
|---|---|
| `analyze comments [--media CODE… \| --owner USERNAME…] [--limit N] [--dry-run] [--redo] [--retry-errors]` | Rates every comment with a local LLM: sentiment towards the GSF and its participants (rules for emoji-only and tag-only comments, then five questions and the comment's target), relevance to the post and, for replies, relevance to the parent comment (-5 … +5). Resumable; editing a prompt re-rates only what the old prompt rated. |
| `analyze comments --export-sample FILE.csv [--sample 150]` | Writes a blind sample stratified by script and post for hand labelling. |
| `analyze communities [--threshold T \| T1,T2,…] [--method louvain\|components] [--min-features N] [--no-absorb] [--graphml FILE]` | Groups users with similar local networks (cosine similarity of follow / engagement / mention vectors; users need at least `min_features` = 2 features). A threshold list prints a sweep table. Then every unclustered leaf of the user graph (one linked account) joins the community of that account, the same leaves the viewer export absorbs (whitelist accounts and influencers never); `community_membership.absorbed_via` names the account, `community_summary.n_absorbed` counts them (`size` does not). `--no-absorb` / `absorb_leaves = false` turns this off. |
| `analyze communities … --name` · `analyze name-communities [--run ID] [--redo] [--dry-run]` | The local LLM names each community (default: of the latest run) after the profiles of its best connected members (those with a biography first) and its shared features, e.g. "Polish Palestine Solidarity" or "Swiss Humanitarian Advocates". Largest first; every prompt lists the names given so far, so names do not repeat. The prompt is `[communities.naming]` in `analysis.toml`. Stored in `community_names`; the viewer export writes them to the bundle (`communities.name`). |
| `analyze activation (--media CODE… \| --owner USERNAME… \| --all) [--per-post] [--out FILE.json] [--graphml FILE]` | Owner audience, primary exposure (interacted), secondary exposure (followers of primary users), crosslinks, each with its follow-list coverage. |
| `analyze report [--history activation --owner …] [--agreement FILE.csv]` | Recent runs and rating summary; activation history across runs; LLM agreement with hand labels. |
| `analyze export-graph [--media CODE… \| --owner USERNAME…] [--aggregate] [--include-unrated] [--pseudonymize] [--out FILE]` | GraphML in `data/export/comment_graph/`. Post nodes (authors, caption, time, counts, mean sentiment) in the centre, one `comment` edge per comment from its author's user node, `weight` = sentiment (-5 … 5) plus relevance and the text, and unweighted `follows` edges between the commenters. `--aggregate` merges a user's comments on a post into one edge (mean sentiment, count). Gephi: layouts need positive weights, so use a filter or the `sentiment` attribute for colouring. |

### Comment rating with llama.cpp

Start the model server first (the analyzer only talks to it over HTTP):

```bash
# once: convert the model (or download a ready bloomz-1b7 GGUF)
python convert_hf_to_gguf.py bigscience/bloomz-1b7 --outtype q8_0 --outfile bloomz-1b7-q8_0.gguf
llama-server -m bloomz-1b7-q8_0.gguf -c 2048 --parallel 2 --port 8080   # add -ngl 99 for the GPU

har-analyzer analyze comments --dry-run            # check the rendered prompts
har-analyzer analyze comments --limit 200          # trial run
har-analyzer analyze comments --export-sample data/label_sample.csv
#   fill in human_sentiment / human_relevance / human_relevance_parent, then:
har-analyzer analyze report --agreement data/label_sample.csv
har-analyzer analyze comments                      # everything (Ctrl+C is safe, the next run resumes)
```

Scores come from the model's probabilities, not from a single sampled answer:

- **Prompts with `labels`** score the answer words, e.g. `labels = { agree = 5, disagree = -5 }`:
  the score is the probability-weighted mean of the words' values.
- **Prompts without `labels`** with `scoring = "expected"` (default) take the probability-weighted
  mean of the number tokens -5 … 5. `scoring = "argmax"` takes the single answer, restricted to
  -5 … 5 with a GBNF grammar. Small models answer "5" to almost everything, so avoid it there.

A prompt table in `analysis.toml` replaces the default table completely (template and labels).
Prompt placeholders: `{subject}`, `{poster}`, `{poster_name}`, `{caption}`, `{comment}`,
`{parent_comment}`.

#### Sentiment in steps

The sentiment towards the GSF is not one prompt but three steps, set in `[comments.sentiment]`
(`analyze comments --write-config` shows all keys; details in ANALYSIS_PLAN.md §5.8):

0. **Rules, no model.** Emoji-only and @mention-only comments (a third of all comments, skipped
   before) get a fixed score: ❤️ 👏 🙏 🇵🇸 +5, 😢 💔 +3, 😂 -3, 🤡 💩 🤮 -5, 🇮🇱 -5 (but 🇮🇱 with 🖕 💩
   +5), a comment that only tags a government, politician or institution (`@auswaertigesamt`) +3.
   Only 😡 goes on to step 2, with a base of -5. Mixed signals (👏👏🤣🤣) go to the model.
1. **Base sentiment.** Five questions (tone, feeling, good or ill wishes, respect or contempt,
   approval), each answered 1 / 0 / -1, summed to -5 … 5.
2. **Target.** Whom the comment is about or said to: the flotilla, politicians, Israel, another
   outside group or another group on the flotilla's side, with the bios of the tagged accounts.
   For politicians, Israel and outside groups the sign is flipped – "Shame on you @bundeskanzler"
   supports the flotilla. `flip_mode = "soft"` (default) weighs the flip by the target
   probabilities, so an unsure target pulls the score towards 0.

`analyze comments` stores one `sentiment` row per comment; `raw_output` holds the rule, the five
answers, the target probabilities and the sign. Neither step shows the post caption.

On the held-out half of the hand-labelled comments (173; two runs):

| | Hostile vs supportive ranked correctly | Supportive comments attacking Israel or governments vs hostile | Same class (−/0/+) | Neutral scored positive | Supportive scored negative |
|---|---|---|---|---|---|
| old single prompt, bloomz-7b1-mt | 92 % | 81 % | 73 % | 13 of 25 | 15 of 57 |
| steps, Qwen2.5-7B-Instruct | 91–92 % | 84–86 % | 77–80 % | 5–6 of 25 | 4–5 of 57 |

The ranking is as good as before; the gain is the calibration (no positive tilt) and the comments
without words, which were skipped before.

**Model:** Qwen2.5-7B-Instruct Q4_K_M (from `Qwen/Qwen2.5-7B-Instruct-GGUF`, 4.7 GB, fits an 8 GB
GPU). The steps were tuned and validated with it only; BLOOMZ was not tested with them. Qwen is a
chat model, so it needs its chat template:

```toml
# analysis.toml
[llm]
model_label = "qwen2.5-7b-instruct-q4_k_m"
prompt_format = "<|im_start|>user\n{prompt}<|im_end|>\n<|im_start|>assistant\n"
parallel = 4
```

```bash
llama-server -m qwen2.5-7b-instruct-q4_k_m-00001-of-00002.gguf -c 8192 --parallel 4 -ngl 99 -fa on --port 8080
```

A comment with words takes six to eleven requests (a second one when the model answers "-" and
then the digit), about 0.5 s per comment on an RTX 3060 Ti.

### Activation over time

Follow lists are sparse, so activation numbers grow as more lists are collected. Collect the
follower lists of the users who interacted with a post and compare the runs:

```bash
har-analyzer targets --need follows --for-owner globalsumudflotilla --limit 100
har-analyzer browse                                 # then save the HAR, move it into source/
har-analyzer ingest
har-analyzer analyze activation --owner globalsumudflotilla
har-analyzer analyze report --history activation --owner globalsumudflotilla
```

## Privacy

HAR files contain session cookies, and the dataset contains personal data of third parties.
`source/` and `data/` are git-ignored, and test fixtures are synthetic. With `--pseudonymize`, the
export replaces user ids and usernames with salted hashes and drops names, bios and the views.
Comment texts and media ids are kept, so a pseudonymized export is not fully anonymous.

The viewer export anonymises small accounts by default: accounts with fewer than `anonymize_below`
followers (`analysis.toml`, 10 000; `--anonymize-below N`) or without a known follower count get a
hashed user id and a `u_<hash>` username, and lose their full name and bio. @mentions of these
accounts, and of accounts that are not in the dataset, are replaced in comment texts, captions and
community labels and community names. Their posts lose the shortcode and get a hashed media id. The salt is stored in
`data/viewer_anonymize.salt`, so the hashes are stable across exports; keep it private. Names written
without `@`, and the thumbnails, are left as they are (`--no-thumbnails` drops them). `--no-anonymize`
turns the step off, and `--pseudonymize` hashes every account instead (and leaves the LLM's community names out). The LLM's community names are written from the bios of anonymised accounts too; they describe a whole community, but read them before publishing a bundle.
`data/04_analysis.sqlite` and labelling samples contain user ids and comment texts as well.
Comment rating runs locally; no text leaves the machine.

## Tests

```bash
.venv/Scripts/python -m pytest
```

`tests/test_synthetic.py` runs every offline command on the synthetic dataset in `tests/synthetic/`
(two small HAR captures with a known outcome for every stage) and checks the results. To run the same
steps yourself and read their output:

```bash
.venv/Scripts/python tests/synthetic/walkthrough.py C:/temp/synthetic   # an empty folder; writes walkthrough.md
```

It starts `tests/synthetic/fake_llm.py`, a keyword stand-in for `llama-server`, so the LLM steps have
known answers. The walkthrough is described in [docs/01-example.md](docs/01-example.md).
