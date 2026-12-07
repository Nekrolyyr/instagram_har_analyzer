# 9. Reference

## All commands

"Example" says whether the synthetic walkthrough runs the command (chapter 1). The commands marked
**online** contact Instagram and are not part of it.

| Command | Reads | Writes | Example |
|---|---|---|---|
| `frames [FILES] [--force]` | `source/*.har` | `01_frames.sqlite` | ✓ |
| `filter [--rebuild] [--report-unknown [--samples]]` | 01 | `02_filtered.sqlite` | ✓ |
| `inspect rules \| unknown [--samples]` | 01 / 02 | screen | ✓ |
| `restructure [--no-whitelist] [--suggest-whitelist]` | 02, `post_whitelist.txt` | `03_dataset.sqlite` | ✓ |
| `ingest [--force] [--rebuild] [--no-whitelist]` | = frames + filter + restructure | | ✓ |
| `ingest --media` | | also `data/media/` | **online** (post pages) |
| `check [--update]` | 03 | `data/baseline.json` | ✓ |
| `export --format csv \| parquet \| graphml [--pseudonymize] [--out DIR]` | 03 | `data/export/<format>/` | ✓ |
| `export --format viewer [options]` | 03, 04, `data/media/` | `data/export/viewer/` | ✓ |
| `media --no-direct --no-browser --from-har [--partial]` | 03, `source/*.har` | `data/media/` | ✓ |
| `media` (direct, browser) | 03 | `data/media/` | **online** |
| `analyze comments [--media … \| --owner …] [--limit N] [--dry-run] [--redo] [--retry-errors]` | 03, LLM | 04 | ✓ (keyword model) |
| `analyze comments --export-sample FILE [--sample N]` / `--write-config` | 03 / – | CSV / `analysis.toml` | ✓ / – |
| `analyze communities [--threshold T[,T…]] [--method …] [--min-features N] [--max-df F] [--no-absorb] [--graphml FILE] [--name]` | 03, 04 | 04 | ✓ |
| `analyze name-communities [--run ID] [--redo] [--dry-run]` | 03, 04, LLM | 04 | ✓ (keyword model) |
| `analyze activation (--media … \| --owner … \| --all) [--per-post] [--out FILE] [--graphml FILE]` | 03 | 04 | ✓ |
| `analyze export-graph [--aggregate] [--include-unrated] [--pseudonymize]` | 03, 04 | `data/export/comment_graph/` | ✓ |
| `analyze report [--history activation …] [--agreement FILE]` | 04 | screen | ✓ |
| `targets [--need profile \| follows] [--for-owner …] …` | 03 | `data/targets.json` | not run (enrichment) |
| `browse [--dry-run] …` | `data/targets.json` | – (the browser records the HAR) | **online** |

All commands take `--root DIR` (default: the current folder) and `-v` for debug output.
`python -m har_analyzer …` works the same.

## Collecting more data (not part of the example)

Most accounts are only seen inside lists, so their profile and their own follow lists are missing.
The enrichment loop fills such gaps:

1. `targets` ranks the accounts that need data by how often they appear in the dataset (a comment or
   being mentioned counts more than a like) and writes them with the newest captured query ids to
   `data/targets.json`. `--for-owner` restricts it to the accounts that interacted with one owner's
   posts – the input for activation (chapter 7).
2. The **console collector** (`collector/ig_profile_collector.js`, pasted into a logged-in browser
   tab) fetches the profiles and list pages and saves them as HAR files; or **`browse`** drives a
   running Firefox, opens each profile and scrolls its follower and following lists while a logging
   extension records the HAR. A list stops at about the target size, at the count Instagram shows,
   when nothing more loads, or after a step and time limit.
3. The new HAR files go into `source/`, and `ingest` adds them.

Both stop at once on a rate limit, a security check or a logout, and pause between accounts.
Automated requests are against Instagram's terms of use and can get the account blocked. The
details are in `PROFILE_ENRICHMENT_PLAN.md` and `BROWSER_AUTOMATION_PLAN.md`.

## Settings that change results

`analysis.toml` in the project root; only changed keys are needed
(`analyze comments --write-config` writes all of them with explanations).

| Setting | Default | Effect |
|---|---|---|
| `[llm] url`, `model_label`, `prompt_format`, `parallel` | llama-server on port 8080 | which model; the label is stored with every result |
| `[comments.sentiment]` questions, templates, `flip`, `flip_mode` | five questions, soft flip | chapter 5 |
| `[comments.sentiment.rules]` | emoji scores | chapter 5, step 0 |
| `[communities] threshold`, `method`, `min_features`, `max_df`, `min_size`, `absorb_leaves`, `comment_sentiment` | 0.5, louvain, 2, 0.05, 3, true, 2.0 | chapter 6 |
| `[communities.weights]` | follows 1, followed by 1, posts 1, owners 0.5, mentions 0.5 | how much each kind of feature counts |
| `[activation] primary`, `include_mentioned` | likes, comments, reposts; no | what counts as primary |
| `[viewer] influencer_min`, `anonymize_below`, `min_community_size`, `sentiment_min_n` | 10 000, 10 000, 5, 5 | chapter 8 |

Changing a prompt or the model settings creates a new prompt hash; the comments are rated again
under it and the old ratings stay. Every analysis run stores its full settings in `analysis_runs`.

## What the data can and cannot say

* **Lists are samples.** Follower, following and liker lists contain what was scrolled through, and
  Instagram shows only part of a large list, in an order it chooses. Every count is a lower bound;
  compare accounts only together with `v_coverage`.
* **Collection follows the data.** Targets are chosen where data already exists, so the sample leans
  towards active accounts. The random order of `targets --randomized` reduces this, it does not
  remove it.
* **No time for likes and follows.** Only posts, comments, replies and mentions have an action time.
  `first_seen` / `last_seen` say when a capture contained something, not when it happened.
* **Instagram changes its answers.** Shape-based reading and the doc_id warning reduce silent
  losses; the regression check finds them afterwards.
* **Model scores** are only comparable within one prompt hash, and only as good as the agreement with
  hand labels shows.
* **Communities** depend on the threshold, `max_df` and the weights. Run the sweep before trusting
  one run. On a small dataset the default `max_df` removes almost everything (chapter 1).
* **Privacy.** The captures and every store contain personal data of third parties and stay local.
  A pseudonymised export still contains comment texts; check the anonymised viewer bundle – and the
  LLM's community names, which are written from biographies – before sharing it.

## Observed while verifying with the example

The walkthrough confirmed the documented behaviour of every offline command. Three details are worth
knowing:

* `restructure --suggest-whitelist` marks an account as "already listed" only if the file has its
  **current** name: gsf_italia, listed as `gsf_italy`, is not marked (the whitelist itself does match
  it through the name history).
* Mentions are matched to accounts by their **current** username only. A mention of an old name
  (`@gsf_italy`) would stay unresolved, although the whitelist and the viewer's anonymisation know
  the old names.
* `media --from-har` logs "keeping the PC and display awake while browsing" although no browser is
  used.
