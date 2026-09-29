# Instagram HAR Analyzer

Turns browser network captures (`.har`) of Instagram sessions into a browsable SQLite dataset
of profiles, posts/reels, comments, likes, follows and related accounts. The spec is in
[APPLICATION.md](APPLICATION.md) and the design in [IMPLEMENTATION_PLAN.md](IMPLEMENTATION_PLAN.md).

## Setup

```bash
python -m venv .venv
.venv/Scripts/python -m pip install -e ".[dev]"          # add ,export for Parquet
```

## Usage

Put the captures in `source/` and run:

```bash
har-analyzer run-all                     # = ingest + filter + restructure
```

Or run the stages one by one:

| Command | Output | Notes |
|---|---|---|
| `har-analyzer ingest [files…] [--force]` | `data/01_frames.sqlite` | Incremental. Files and frames already ingested are skipped. |
| `har-analyzer filter [--rebuild] [--report-unknown [--samples]]` | `data/02_filtered.sqlite` | Incremental. Use `--rebuild` after changing rules. |
| `har-analyzer restructure` | `data/03_dataset.sqlite` | Always a full, deterministic rebuild. |
| `har-analyzer export --format csv\|parquet\|graphml [--pseudonymize]` | `data/export/<format>/` | GraphML opens in Gephi, networkx, yEd and similar tools. |
| `har-analyzer inspect rules\|unknown` | stdout | Shows the filter decisions per rule, or the calls that no rule matched. |
| `har-analyzer check [--update]` | `data/baseline.json` | Regression check on your real data. The first run writes the baseline. Later runs fail when a table shrinks or errors grow. |

The filter logs a **doc_id drift** warning when a known GraphQL query arrives with a new
`doc_id`. That means Instagram deployed a new version of the query, so check that its
extractor still produces data.

(`python -m har_analyzer …` works the same.)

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
| `related_accounts` | Accounts Instagram suggests as related to a profile. |
| `unresolved_usernames`, `extract_errors`, `build_info` | Bookkeeping. |

Views:
- `v_profile`: one row per user with JSON arrays `follower_ids`, `follows_ids`, `repost_media_ids` and `media_ids`.
- `v_media`: one row per media with `author_ids`, `like_user_ids`, `comments`, `comment_user_ids` and `repost_user_ids`.
- `v_coverage`: how many followers, following, likes or comments were collected compared with the count Instagram reports.

The lists are only as complete as what was scrolled through in the browser. Check `v_coverage`
before interpreting absolute numbers.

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

-- Collection completeness
SELECT label, relation, expected, collected, ROUND(100.0 * collected / expected, 1) AS pct
FROM v_coverage WHERE expected > 0 ORDER BY pct DESC;
```

From Python: `pandas.read_sql("SELECT * FROM v_media", sqlite3.connect("data/03_dataset.sqlite"))`.

## Privacy

HAR files contain session cookies, and the dataset contains personal data of third parties.
`source/` and `data/` are git-ignored, and test fixtures are synthetic. With `--pseudonymize`, the
export replaces user ids and usernames with salted hashes and drops names, bios and the views.
Comment texts and media ids are kept, so a pseudonymized export is not fully anonymous.

## Tests

```bash
.venv/Scripts/python -m pytest
```
