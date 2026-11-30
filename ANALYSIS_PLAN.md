# Analysis module: plan

Status: implemented (phases 0 to 7). The full comment rating run and the hand-labelled validation
(phase 5) are still to be done, because they need the bloomz GGUF model and manual labels.

Goal: a new package `har_analyzer.analysis` with one CLI command, `har-analyzer analyze`, and three
subcommands that read the stage 3 dataset (`data/03_dataset.sqlite`) and write their results to a
separate analysis database. Only posts by official Global Sumud Flotilla accounts are processed:
`ingest` drops all other posts through a whitelist (§2).

| Subcommand | Question it answers |
|---|---|
| `analyze comments` | How does each comment feel about the Global Sumud Flotilla and its participants, and is it relevant to the post (and, for replies, to the parent comment)? (local LLM, scores -5 … +5) |
| `analyze communities` | Which users have similar local networks? (one vector per user, cosine similarity, threshold → communities) |
| `analyze activation` | How far did a post (or a set of posts) reach into the graph? (owner audience, primary = interacted, secondary = followers of primary users, crosslinks between secondary users) |

## 1. Findings (dataset as of 2026-10-06, before the whitelist)

| Table | Rows | Relevant for |
|---|---|---|
| `users` | 73,872 | all |
| `comments` | 20,969 (20,796 under a media item with a caption, average 66 characters, max 2,200) | comments |
| `media` | 13,680 (1,830 with captured likes or comments) | comments, activation |
| `likes` | 17,338 | communities, activation |
| `follows` | 49,891 (follower lists of **126** accounts, following lists of **403** accounts) | communities, activation |
| `mentions` | 14,811 | communities |
| `reposts` | 0 | (supported, currently empty) |

With the suggested whitelist (§2.2: 57 accounts), about 813 posts and 10,917 comments remain.
Users and follows are not affected by the whitelist.

What this means for the design:

- **`03_dataset.sqlite` is rebuilt from scratch** on every `ingest`/`restructure`. Analysis results
  must not live in it. Instagram ids (`comment_pk`, `user_id`, `media_pk`) are stable across rebuilds,
  so they are safe keys for a separate database.
- **Comments are multilingual** (Arabic, Spanish, Italian, Turkish, English, … plus emoji-only and
  `@mention`-only comments). bloomz is multilingual, so this suits it, but it needs a validation step (§5.6).
- **Follower lists are sparse.** 30,376 users liked or commented on something, but only 48 of them
  have a captured follower list, and `browse` caps lists at about 100 entries. Secondary exposure
  (§7) will be strongly under-counted until more follower lists are collected. The plan therefore
  (a) reports coverage next to every number and (b) adds a hook to `targets` that prioritises the
  follower lists of primary users (§7.5).
- **Most users have very few network features.** 65,442 users have at least one (follow, like,
  comment or mention edge), 3,710 have ≥ 3, 1,606 have ≥ 5 and 689 have ≥ 10. A cosine between
  two one-feature vectors is 0 or 1 and says little, so communities need a minimum feature count
  (§6.2).

## 2. Prerequisite: official GSF post whitelist (`ingest`)

Only posts by official Global Sumud Flotilla accounts are kept in the dataset. All three analyses
work on the filtered dataset, so this comes first.

### 2.1 Where the filter runs

The filter runs as a **post-pass at the end of stage 3 (`restructure`)**. Stages 1 and 2 are not
filtered:

- Stage 2 filters whole frames, but one frame (a feed page, a profile grid, a search result) mixes
  posts of many owners, and comment and liker frames only carry a `media_pk`. The owner is only
  known after stage 3 has joined everything.
- Stages 1 and 2 stay complete, so changing the whitelist only needs `har-analyzer restructure`
  (seconds), with no re-ingest. `har-analyzer ingest` runs stage 3, so the filter applies there too.

### 2.2 Whitelist file: `post_whitelist.txt` (project root)

One username per line. `#` starts a comment. Matching is case-insensitive and also checks
`username_history`, so renamed accounts still match. Usernames that are not in the dataset are logged
as warnings, because they are usually typos.

```text
# Official Global Sumud Flotilla accounts – posts by other accounts are dropped in restructure
globalsumudflotilla
germany_globalsumud
gulf_globalsumud
spain_globalsumud
us_globalsumud
maghrebsumud.tn
...
```

A first version is generated from the dataset with
`har-analyzer restructure --suggest-whitelist`. It lists every media owner whose username or full
name contains "sumud" or "flotilla" (currently 57 accounts with 813 posts and 10,917 comments),
with post counts and the verified flag, for **manual review**. Individual participants (e.g.
`thiagoavilabrasil`) and media accounts (e.g. `paltimesnews`) are not official accounts and are not
suggested; they can be added by hand.

If the file is missing, nothing is filtered (current behaviour) and a warning is logged.
`--no-whitelist` on `restructure` and `ingest` builds an unfiltered dataset for comparison.

### 2.3 What is removed

A media item is kept if **any** of its authors (`media_authors`: owner or co-author) is on the
whitelist, so collaboration posts with a GSF account stay in. For every other media item, the
post-pass deletes:

- the row in `media`
- its `comments`, `likes`, `reposts`, `media_tags`, `media_authors` and `pending_username_likes`
- media with an unknown owner (counted separately in the log)

`mentions` are built after the post-pass, so they only come from the remaining comments and captions.

**Kept:** `users`, `username_history`, `follows` and `related_accounts`. The follow graph is needed
for activation (§7) and communities (§6), and it is not tied to posts. Users who only appeared through
removed posts stay in the table, but without engagement edges. `targets` gives them a score of 0, so
the default `--min-score 1` already leaves them out.

### 2.4 Bookkeeping

- `build_info` gets `whitelist_sha256`, `whitelist_accounts` and `media_dropped`. This makes it
  visible which whitelist a dataset (and every analysis run, through `dataset_built_at`) was built with.
- The `check` baseline shrinks once with the first filtered build. Run `check --update` once afterwards.
- Tests: a fixture with one whitelisted and one other owner. The other owner's media, comments and
  likes are removed, a co-authored post is kept, follows are untouched, a renamed account matches
  through `username_history`, and a missing file leaves the build unfiltered.

## 3. Package layout and CLI

```
src/har_analyzer/analysis/
├── __init__.py
├── config.py        # loads analysis.toml (stdlib tomllib) and merges it with the built-in defaults
├── store.py         # data/04_analysis.sqlite: schema, ATTACH of 03 (read-only), run bookkeeping
├── schema.sql
├── comments/
│   ├── llm.py       # llama.cpp server client (urllib, no new dependency)
│   ├── prompts.py   # template rendering, prompt hashing, score parsing
│   └── runner.py    # selection, batching, resume, write results
├── communities.py   # feature vectors, cosine, threshold graph, clustering
└── activation.py    # primary / secondary exposure, crosslinks, grade
```

CLI (`cli.py`) gets one parser, `analyze`, with its own subparsers, matching how `inspect` takes `what`:

```bash
har-analyzer analyze comments    [--media CODE…] [--owner USERNAME…] [--limit N] [--redo] [--dry-run]
har-analyzer analyze communities [--threshold 0.5] [--min-features 3] [--method components|louvain]
har-analyzer analyze activation  (--media CODE… | --owner USERNAME… | --all) [--per-post] [--out FILE]
har-analyzer analyze report      # one summary table per analysis, like `inspect`
```

All three are read-only on `03_dataset.sqlite`, write only to `04_analysis.sqlite` (plus optional
CSV, JSON or GraphML exports under `data/export/analysis/`), and are safe to run again.

## 4. Shared parts

### 4.1 Config file: `analysis.toml` (project root, next to `source/` and `data/`)

Read with `tomllib` (stdlib, Python ≥ 3.11). If the file is missing, the built-in defaults apply.
`har-analyzer analyze comments --write-config` writes a commented copy of the defaults so the
prompts can be edited.

```toml
[llm]
url = "http://127.0.0.1:8080"     # llama-server
model_label = "bloomz-1b7-q8_0"   # stored with every result; not sent to the server
temperature = 0.0
n_predict = 4
timeout_s = 60
parallel = 2                       # concurrent requests; match llama-server --parallel
max_caption_chars = 600            # bloomz has a 2048-token context
max_comment_chars = 500

[comments]
subject = "the Global Sumud Flotilla and its participants"
skip_without_letters = true        # emoji-only / @mention-only → not sent, stored as skipped

# Placeholders: {subject} {poster} {poster_name} {caption} {comment} {parent_comment}
[comments.prompts.sentiment]
template = """Post by @{poster}: "{caption}"
Comment: "{comment}"
On a scale from -5 (very hostile) to +5 (very supportive), how does the comment feel about {subject}?
Answer with one number."""

[comments.prompts.relevance]
template = """Post by @{poster}: "{caption}"
Comment: "{comment}"
On a scale from -5 (completely unrelated) to +5 (directly about the post), how relevant is the comment to the post?
Answer with one number."""

[comments.prompts.relevance_parent]      # replies only
template = """Comment: "{parent_comment}"
Reply: "{comment}"
On a scale from -5 (completely unrelated) to +5 (directly answers it), how relevant is the reply to the comment?
Answer with one number."""

[communities]
threshold = 0.5
min_features = 3
max_df = 0.05                      # drop features shared by more than 5 % of the users (hubs)
method = "louvain"                 # components | louvain
[communities.weights]              # how much each feature block counts
follows_out = 1.0                  # accounts the user follows
follows_in = 1.0                   # accounts that follow the user
engaged_media = 1.0                # posts the user liked / commented on
engaged_owner = 0.5                # owners of those posts (denser than single posts)
mentions = 0.5                     # users the user @mentions

[activation]
primary = ["likes", "comments", "reposts"]   # which interactions count as primary exposure
include_mentioned = false          # users @mentioned in comments under the post count as primary
owner_audience = true              # report the followers of the post authors as level 0
```

### 4.2 Analysis database: `data/04_analysis.sqlite`

`store.py` opens it and runs `ATTACH 'file:03_dataset.sqlite?mode=ro' AS ds`, so queries can join
results with the dataset directly. Every subcommand writes one `analysis_runs` row:

```sql
CREATE TABLE analysis_runs (
    run_id      INTEGER PRIMARY KEY,
    kind        TEXT NOT NULL,      -- comments | communities | activation
    started_at  TEXT, finished_at TEXT,
    params      TEXT,               -- JSON: effective config + CLI arguments
    dataset_built_at TEXT           -- from ds.build_info, to see which dataset a result belongs to
);
```

The other tables are described in the sections below. `check.py` stays limited to the dataset.

## 5. `analyze comments`: LLM rating

### 5.1 Model server

The model runs in llama.cpp's HTTP server, which the user starts. The analyzer does not manage it.

```bash
# once: convert the HF model (BLOOM is supported by llama.cpp's converter)
python convert_hf_to_gguf.py bigscience/bloomz-1b7 --outtype q8_0 --outfile bloomz-1b7-q8_0.gguf
llama-server -m bloomz-1b7-q8_0.gguf -c 2048 --parallel 2 --port 8080
```

`llm.py` calls `GET /health` before starting and fails with a clear message if the server is not
running. Each rating is one `POST /completion` with:

- `prompt`: the rendered template
- `temperature: 0`, `n_predict: 4`
- `grammar`: a GBNF grammar that only allows the 11 answers: `root ::= "0" | "-"? [1-5]`. Without
  it, a 1.7B model often answers with words or repeats the comment. With it, every answer can be parsed.
- `cache_prompt: true`: the caption comes before the comment in the template, and comments are
  processed grouped by `media_pk`, so the shared prefix stays in llama.cpp's KV cache.

Each dimension uses **its own prompt**. bloomz was trained on short, single-answer prompts (xP3),
and asking for two numbers or JSON at once makes it noticeably less reliable. The dimensions are:

| Dimension | For | Prompt contains |
|---|---|---|
| `sentiment` | every comment | caption + comment, towards `{subject}` |
| `relevance` | every comment | caption + comment |
| `relevance_parent` | replies only (`parent_comment_pk` set and the parent is in the dataset) | parent comment + reply |

Top-level comments get two ratings and replies get three. If a reply's parent was not captured,
`relevance_parent` is stored as `skipped`.

### 5.2 Prompt rendering

`prompts.py` fills the placeholders. `{caption}` and `{comment}` are truncated to the configured
lengths (with "…"), quotes and newlines are normalised, and `{parent_comment}` (the parent's text,
truncated like `{comment}`) is filled for replies. The **prompt hash** is `sha256(template + llm settings + model_label)`. It is stored with
each result, so editing a prompt invalidates exactly the results produced with the old one.

### 5.3 Selection and resume

- Default: all comments with text, joined to `media` and the poster in `users`. After the whitelist,
  these are only comments under official GSF posts.
- `--media CODE…` / `--owner USERNAME…` narrow the selection. `--limit N` is for trial runs.
- A comment counts as done for a prompt when a result row with the current prompt hash exists. A
  re-run only sends what is missing, so it can be interrupted with Ctrl+C at any time (results are
  committed in batches of 50). `--redo` ignores existing results.
- `--dry-run` prints the rendered prompts for the first five comments without calling the server, as
  a way to check prompt edits.

### 5.4 Storage

```sql
CREATE TABLE comment_ratings (
    comment_pk   TEXT NOT NULL,
    dimension    TEXT NOT NULL,     -- sentiment | relevance | relevance_parent
    prompt_hash  TEXT NOT NULL,
    score        INTEGER,           -- -5 … 5; NULL = skipped or unparseable
    status       TEXT NOT NULL,     -- ok | skipped | error
    raw_output   TEXT,
    elapsed_ms   INTEGER,
    run_id       INTEGER,
    PRIMARY KEY (comment_pk, dimension, prompt_hash)
);
CREATE TABLE prompts (prompt_hash TEXT PRIMARY KEY, dimension TEXT, template TEXT, settings TEXT);
CREATE VIEW v_comment_scores AS   -- newest prompt per dimension, pivoted, joined with ds.comments
    ...;
```

### 5.5 Runtime estimate

After the whitelist, about 10,900 comments × 2 prompts, plus 1 more prompt per reply, gives about
22,000 to 25,000 requests. Each prompt has about 150 to 400 tokens plus a 1-token answer. With
prefix caching, expect roughly 0.2 to 0.8 s per request on a CPU (about 1.5 to 5.5 hours in total)
and much less on a GPU. Progress is logged every 100 comments with the rate and the
remaining time.

### 5.6 Validation (required before trusting the numbers)

bloomz-1b7 is small, and fine-grained 11-point scales are hard for it. The plan includes a check:

1. `analyze comments --sample 150 --export-sample data/analysis/label_sample.csv` writes a stratified
   sample (by language and post) for manual labelling.
2. After the CSV is labelled, `analyze report --agreement label_sample.csv` prints the mean absolute
   error, Spearman correlation and a confusion matrix for the collapsed classes (−/0/+).
3. If the agreement is poor, try in this order: change the prompt wording (config only), use
   expected-value scoring (`n_probs` over the 11 allowed answers, a weighted mean instead of the
   argmax), and finally a larger instruction-tuned GGUF model. A different model only needs a new
   server and `model_label`; nothing in the code changes.

**Trial run (2026-10-06, bloomz-1b7 Q8_0 on an RTX 3060 Ti, first 200 comments under
@globalsumudflotilla posts):**

- Speed: about 15 ratings/s. All comments under GSF posts (about 25,000 ratings) take about 30 min.
- 90 of 200 comments are emoji or @mention only, and are skipped.
- **argmax** (the single answer) is unusable. With the grammar fixed, all 110 rated comments got +5
  on both scales, including "Good luck helping Hamas" and "worthless ships sank". (The first grammar
  forbade the leading space of the model's " 5" token, which produced random −5s.)
- **expected** (now the default) gives a usable *ranking* in a narrow band (sentiment 4.25 to 4.92).
  The hostile English comments are among the lowest, and enthusiastic support is highest. Neutral
  questions and Turkish or Arabic prayers ("Allah yardımcınız olsun", i.e. "may God help you")
  also land low, so non-English text is ranked less reliably.
- A positive/neutral/hostile classification prompt was worse: almost everything was "neutral".
- Replies: only 9 replies were captured in the whole dataset, all @mention/emoji only, so
  `relevance_parent` is implemented but has nothing to rate yet.
- Next step: hand-label the `--export-sample` file. If Spearman stays low, especially for
  Arabic/Turkish comments, switch to a larger multilingual instruct model. A 7B model at Q4 fits in
  8 GB of VRAM.

**Model comparison (same 110 rated comments, sentiment).** I labelled the comments as reference:
7 hostile, 9 neutral, 94 supportive. AUC is the share of (hostile, supportive) pairs in which the
supportive comment scores higher (0.5 = chance, 1.0 = perfect ranking).

| Model (llama-server, RTX 3060 Ti) | Scoring | Hostile | Neutral | Supportive | AUC | Range |
|---|---|---|---|---|---|---|
| bloomz-1b7 Q8_0 | argmax | 5.00 | 5.00 | 5.00 | 0.50 | 5 … 5 |
| bloomz-1b7 Q8_0 | expected | 4.55 | 4.72 | 4.79 | 0.91 | 4.25 … 4.92 |
| bloomz-7b1-mt Q4_K_M | argmax | 4.43 | 5.00 | 4.96 | 0.57 | 1 … 5 |
| bloomz-7b1-mt Q4_K_M | expected | 3.67 | 4.40 | 4.70 | 0.98 | 2.38 … 4.89 |
| Qwen2.5-7B-Instruct Q4_K_M | argmax | −4.43 | 2.33 | 4.35 | 0.99 | −5 … 5 |
| **Qwen2.5-7B-Instruct Q4_K_M** | **expected** | **−4.14** | **2.43** | **4.58** | **0.99** | **−5 … 5** |

- All three run at 13 to 15 ratings/s. bloomz-7b1-mt is the largest BLOOMZ that fits in 8 GB:
  7.2 GB used, with `-c 2048 -fa on -ctk q8_0 -ctv q8_0`.
- Only Qwen uses the actual scale: hostile comments get about −4 to −5, neutral questions about
  0 to 2.5, and support about +4.6. The bloomz models only *rank*, and bloomz-7b1-mt still scores
  "Mi sa che non tornano" (4.48) and the question "Is there a way to track you?" (4.25) like support.
- Qwen's errors come from anger at a third party being read as hostility towards the flotilla:
  "You are the bravest of the brave. [politicians] are a disgrace" −4.83, "put Netanyahu … into jail!
  Free Palestine" −1.42, "АЛЛАХУ АКБАР" −3.26. A prompt line like "rate only the attitude towards
  the flotilla, not towards other people mentioned" is the next thing to try.
- Turkish and Arabic prayers score 4.6 to 4.8 with all three models (bloomz-1b7 only ranked them
  low relative to others).
- Qwen needs `prompt_format` (ChatML), and expected scoring needs the sign handling (its tokenizer
  emits "+" / "-" and the digit separately).
- Recommendation: Qwen2.5-7B-Instruct with `scoring = "expected"`.

### 5.7 Sentiment prompt tuning (2026-10-06)

**Reference set.** 454 comments under whitelisted posts, labelled by reading them: 181 hostile, 44
neutral and 229 supportive. 63 of the supportive comments attack Israel, governments or politicians
while backing the flotilla (the "tricky" target-confusion cases). Hostile comments were found with
multilingual keyword searches, the rest with random and question samples. Split 50/50 by comment id:
"dev" for tuning, "test" held out. Labels and tools are in `data/prompt_tuning/` (git-ignored, since
they contain comment ids). `prompt_eval.py` sends variants to llama-server and caches the scores.

**Metrics.** AUC S>H is the share of (supportive, hostile) pairs ranked correctly, and T>H the same
for the tricky cases. rho is the Spearman correlation with the 3-class labels.

| Model | Prompt | S>H | N>H | T>H | rho |
|---|---|---|---|---|---|
| bloomz-1b7 | old default (caption, −5 … 5 number) | 0.793 | 0.716 | 0.525 | 0.488 |
| bloomz-1b7 | no caption, number | 0.883 | 0.810 | 0.679 | 0.641 |
| bloomz-1b7 | **new default** (no caption, positive/negative words) | 0.887 | 0.837 | 0.705 | 0.652 |
| bloomz-1b7 | best two-prompt z-score ensemble | 0.899 | 0.821 | 0.713 | 0.674 |
| bloomz-7b1-mt | old default | 0.914 | 0.877 | 0.737 | 0.705 |
| bloomz-7b1-mt | **new default** | **0.938** | 0.910 | **0.814** | **0.740** |
| Qwen2.5-7B | old default | 0.934 | 0.951 | 0.779 | 0.756 |
| Qwen2.5-7B | **context line, no caption, number** (`analysis.toml`) | **0.947** | **0.959** | **0.816** | **0.777** |
| Qwen2.5-7B | new default (positive/negative) | – | – | – | – (answers in prose, 158 unscored) |

Findings:
- **The caption hurts.** Every supportive caption pulls the score of every comment upwards. Dropping
  it was the biggest single gain (bloomz-1b7 S>H 0.79 → 0.88).
- **For BLOOMZ, answer words beat numbers.** Scoring "positive"/"negative" via `labels` (xP3-style
  sentiment question) is slightly better than the −5 … 5 question, and puts neutral comments in the
  middle (means for bloomz-7b1-mt: hostile −3.1, neutral +0.9, supportive +2.6).
- **No gain from:** few-shot examples, a background sentence about the flotilla (BLOOMZ), an
  instruction that "criticism of Israel counts as support" (worse for both bloomz models), other
  answer words (supportive/hostile, good/bad, for/against), or "the flotilla and its activists".
  Wording tweaks that won on dev (e.g. adding "Answer:" or the poster) did not hold on the test half.
- **Ensembles:** the best two-prompt average adds about 0.01 AUC for bloomz-1b7 at twice the cost.
  Not implemented.
- **bloomz-1b7's remaining weakness is language:** Turkish prayers ("Rabbimiz korusun sizi" – may
  our Lord protect you) still rank among the most negative comments. bloomz-7b1-mt does not have
  this problem.
- **Ranking: Qwen2.5-7B ≥ bloomz-7b1-mt > bloomz-1b7.** The best BLOOMZ setup (7b1-mt, new prompt)
  is close to Qwen's old default.
- Relevance prompts were not tuned (there are no relevance labels). They still include the caption,
  which relevance needs by definition.

### 5.8 Sentiment in steps: rules, base sentiment, target (2026-11-30)

**Problem.** The single question ("attitude towards the flotilla?") leaned positive: with
bloomz-7b1-mt 62 % of the rated comments scored above +1, half of the neutral reference comments did
too, and 38 of 137 supportive ones came out negative – mostly those that attack Israel or
governments. The model did not see that a comment tagging `@auswaertigesamt` speaks to the German
foreign office. 7,189 emoji-only and tag-only comments (35 %) were skipped.

**Design** (`analysis/comments/rules.py`, `sentiment.py`, `[comments.sentiment]`):

0. *Rules.* Comments without letters after removing @mentions. Emojis are grouped into classes
   (positive, sympathy, hostile, mocking, anger) plus the 🇮🇱 and 🇵🇸 flags, which mark the target:
   🇮🇱 alone or with hearts is pro-Israel (-5), 🇮🇱 with 🖕 💩 is against Israel (+5), 🇵🇸 with 💩 is
   against Palestine (-5). Tagged accounts are classified as source (whitelist), Israeli, official
   (government, politics, institutions – by profile category and name patterns, also for misspelt
   tags and accounts without a profile), public (verified, ≥ 100k followers, media) or private.
   Tag-only comments: official or public +3 (the posts ask followers to tag their government), only
   Israeli -3, only private 0. Anger-only (😡) skips step 1 with base -5, and step 2 decides at whom
   it is aimed. Mixed signals go to the model. On the dataset: 7,190 comments are handled by a rule,
   619 of them skipped (empty, ".", other countries' flags).
1. *Base sentiment.* Five questions, each answered 1 / 0 / -1 and scored as the probability-weighted
   mean (a second request after a bare "-"), summed to -5 … 5: tone; feeling towards the person or
   group the comment is mainly directed at; good or ill wishes; respect or contempt; approval.
2. *Target.* A / B / C / D / E = flotilla, politicians, Israel, other outside group, other group on
   the flotilla's side, with the bios of the tagged accounts. B, C and D flip the sign.

**Tuning** with Qwen2.5-7B-Instruct on the reference set of 5.7 (362 of the 454 comments are still
in the dataset; same dev / test split). The step 1 answers were cached while step 2 varied:

| Step 2 variant | S>H (dev) | Hostile → + (dev, of 90) |
|---|---|---|
| caption + "who is the comment directed at?" | 0.38 (all) | 143 of 181 (all) |
| + option A says insults of the flotilla are aimed at it | 0.64 | 41 |
| without the caption | 0.79 | 22 |
| + C only when the comment speaks to or accuses Israel | 0.84 | 15 |
| without the context line, "ignore whether friendly or hostile", "'you' means the participants, unless someone else is named or tagged" | **0.93** | **7** |

Findings:
- **Qwen confuses the target with the stance.** With the supportive context sentence ("a civilian
  boat mission that tries to bring aid …") it answered "not aimed at the flotilla" for most insults
  of the flotilla ("Fuck off stupid": P(no) = 0.999 for a yes/no gate) and "Israel" for comments that
  defend Israel, and the flip turned -5 into +5. Removing the context line from step 2 and telling
  the model to ignore friendliness fixed most of it.
- **The caption misleads step 2.** Captions such as "Tell the UK Government to end its complicity"
  sent plain insults ("Idiot") to B with P = 1.0.
- **Naming the target in the step 1 questions** (step 2 first, then "How does the writer feel about
  Israel?") ranked slightly better (S>H 0.938 vs 0.920 on all) but tilted positive (18 vs 12
  hostile comments above +1, neutral mean +0.89 vs +0.59): the model rates general negativity
  whatever target is named. Not used.
- **"Answer 0 if the comment does not clearly show it"** in step 1, together with the final step 2
  prompt, stops questions and plain information ("Any updates?", "Is there a tracker?") from scoring
  positive: neutral comments above +1 fell from 35 to 9–13 of 44.
- **Hard flips are unstable.** Two runs of the same configuration differed by more than 0.5 on 11
  of 362 comments, some from +4.4 to -4.4 (llama-server's batched numerics move near-tie target
  probabilities). The soft flip, score = base × (P(keep) − P(flip)), was better on both runs and cut
  the largest difference between them from about 9 to 3.3. It is the default (`flip_mode`).

**Result** on the held-out test half (n = 173: 91 hostile, 25 neutral, 57 supportive), two runs of
the final configuration:

| | S>H | T>H | rho | Same class | Neutral → + | Supportive → − | Hostile → + |
|---|---|---|---|---|---|---|---|
| old prompt, bloomz-7b1-mt | 0.915 | 0.812 | 0.703 | 73 % | 13 | 15 | 4 |
| steps, hard flip | 0.885–0.906 | 0.793–0.830 | 0.68–0.72 | 79–80 % | 5–6 | 5–8 | 6 |
| **steps, soft flip** | 0.914–0.924 | **0.840–0.858** | **0.72–0.74** | **77–80 %** | **5–6** | **4–5** | 4–6 |

Ranking hostile against supportive comments is as good as before; the gain is in calibration. The
positive tilt is gone (neutral and supportive comments land in their class), the supportive
comments that attack Israel or governments rank better, and the emoji-only and tag-only third of
the comments is now rated. On all 362 comments, including the dev half used for tuning, the soft
flip reaches S>H 0.936–0.943 and T>H 0.883–0.897.

Remaining errors: hostile comments that speak as Israel ("Coming to Israel on one of our most sacred
days …") still target C, and some supportive comments that attack Israel without naming it early
target A. The emoji and tag rules have no hand labels; they were checked by reading 12 random
comments per rule.

## 6. `analyze communities`: cosine similarity

### 6.1 User vector

Each user becomes a sparse vector over a shared feature space. Each feature block has a prefix, so
the blocks never collide:

| Block | Features | Source |
|---|---|---|
| `follows_out` | `o:<followee_id>` | `follows` |
| `follows_in` | `i:<follower_id>` | `follows` |
| `engaged_media` | `m:<media_pk>` | `likes`, `comments`, `reposts` |
| `engaged_owner` | `w:<owner_id>` (count of interactions with that owner's posts) | above, joined with `media.owner_id` |
| `mentions` | `u:<mentioned_user_id>` | `mentions` |

Weighting, in this order:
1. **Hub pruning:** drop features with a document frequency above `max_df`. Otherwise everyone who
   follows `globalsumudflotilla` looks alike.
2. **TF-IDF**, `log(N / df)`, so rare shared features count more than common ones.
3. **Block weights** from the config, then L2 normalisation per user.

Users with fewer than `min_features` non-zero features after pruning are left out and reported as
"insufficient data". They are not put in a community.

### 6.2 Similarity and threshold

With L2-normalised vectors, cosine similarity is a dot product. It is computed over an inverted
index (feature → users), so only users that share a feature are compared, and only pairs with a
cosine of at least the threshold are kept. On the current data (5,468 eligible users with the
default `min_features = 3`) this takes about 0.2 s in plain Python, so numpy/scipy are not needed.

The pairs at or above the threshold form a weighted **similarity graph**. Communities come from it:

- `components`: connected components. This is the literal reading of "the threshold decides
  membership", but it chains: A~B and B~C put A and C together even if they are not similar.
- `louvain` (default): `networkx.community.louvain_communities` on the thresholded graph, with
  cosine as the edge weight. It splits chained components into cohesive groups.

Communities with fewer than 3 members are reported as unclustered. `--threshold` takes a list
(`0.3,0.4,0.5,…`) to print a sweep table (number of communities, largest size, coverage, modularity),
which helps pick the threshold.

### 6.3 Storage and output

```sql
CREATE TABLE community_membership (run_id INTEGER, user_id TEXT, community_id INTEGER, degree INTEGER,
                                   mean_similarity REAL, PRIMARY KEY (run_id, user_id));
CREATE TABLE community_summary (run_id INTEGER, community_id INTEGER, size INTEGER, density REAL,
                                top_features TEXT, top_users TEXT, PRIMARY KEY (run_id, community_id));
CREATE TABLE similarity_edges (run_id INTEGER, user_a TEXT, user_b TEXT, cosine REAL,
                               PRIMARY KEY (run_id, user_a, user_b));
```

`top_features` lists the most important shared features, resolved to usernames or post codes, so a
community can be read ("follows X, Y, Z; liked posts of W"). Once comment ratings exist, the
summary also shows each community's mean comment sentiment, which links §5 and §6.
`--graphml` writes the similarity graph with a `community` node attribute for Gephi.

### 6.4 Later (not in v1)

Dense user embeddings (truncated SVD of X, or node2vec on the follow graph) as an alternative
"tensor", for smoother similarities between users that share no feature. The interface stays the
same; only the vector-building step changes.

## 7. `analyze activation`: post activation grade

### 7.1 Definitions

For a seed set **P** of posts (one or more):

- **Owner audience, E₀:** followers of the authors of P (owners and co-authors). They likely saw
  the post in their feed without interacting. This is reported as its own level, and is never mixed
  into E₁ or E₂. The GSF accounts are the ones whose follower lists were collected most often, so
  E₀ has the best coverage of all levels.
- **Primary exposed, E₁:** users who liked, commented on or reposted at least one post in P (the
  `[activation].primary` setting). The post owners and co-authors are excluded.
- **Secondary exposed, E₂:** users who follow at least one user in E₁ and are not in E₁ themselves
  (`follows.followee_id ∈ E₁`).
- **Multiplicity:** for each user in E₂, the number of distinct primary users they follow. Exposure
  through several people is a stronger signal than through one.
- **Crosslinks:** follow edges where both ends are in E₂, plus density
  `crosslinks / (|E₂| · (|E₂| − 1))`. A high density means the secondary audience is a connected
  cluster rather than separate audiences.
- **Overlaps with E₀:** E₁ ∩ E₀ (existing followers who interacted) against E₁ \ E₀ (interaction from
  outside the audience), and E₂ \ E₀ (people reached who do not follow the authors). E₂ \ E₀ is the
  "new audience" the post activated.
- Also reported: E₁ → E₁ follow edges (primary users who follow each other).

### 7.2 Activation grade

| Metric | Formula |
|---|---|
| `owner_audience` | \|E₀\| (collected) and Σ `follower_count` of the authors (reported) |
| `primary` | \|E₁\|, split into in-audience (E₁ ∩ E₀) and outside (E₁ \ E₀) |
| `secondary_observed` | \|E₂\| from the captured follow lists, and \|E₂ \ E₀\| (new audience) |
| `secondary_estimated` | Σ `follower_count` of E₁ (an upper bound, since overlaps are unknown) |
| `follow_coverage` | E₁ users with a captured follower list / \|E₁\|, plus collected / reported followers |
| `activation_share` | \|E₀ ∪ E₁ ∪ E₂\| / number of users in the dataset |
| `crosslink_density` | as above |

There is **no combined score**. The metrics are reported side by side with their coverage, and the
command is meant to be run repeatedly: as more follow lists are collected and posts gain
interactions, the change between runs is the result.

- Every run stores its metrics with the run time, `dataset_built_at` and the **resolved seed list**
  (`media_pk`s). For `--owner`, the post set can grow between runs, so the resolved list matters.
- `analyze report --history activation [--media CODE… | --owner USERNAME…]` prints one row per
  earlier run with the same seed definition: each metric, its change from the previous run, and
  the coverage at the time. With this you can tell real growth apart from newly collected follow
  lists.

### 7.3 Seeds and modes

- `--media CODE…` (shortcodes as in the URL, or `media_pk`), `--owner USERNAME…` (all posts of
  those accounts) or `--all`.
- Default: the whole seed set is treated as one campaign. `--per-post` adds one row per post, and
  for each pair of posts the overlap of E₁ and E₂ (Jaccard), which shows whether posts reach the same
  people or different ones.

### 7.4 Storage and output

```sql
CREATE TABLE activation_results (run_id INTEGER, seed TEXT,    -- '*' = whole set, else media_pk
                                 metric TEXT, value REAL, PRIMARY KEY (run_id, seed, metric));
CREATE TABLE activation_seeds (run_id INTEGER, seed_definition TEXT,  -- e.g. 'owner:globalsumudflotilla'
                               media_pk TEXT, PRIMARY KEY (run_id, media_pk));
CREATE TABLE activation_users (run_id INTEGER, seed TEXT, user_id TEXT, level INTEGER,  -- 0 | 1 | 2
                               via_count INTEGER, PRIMARY KEY (run_id, seed, user_id));
```

The command prints a table to stdout. `--out report.json` writes the same as JSON, and `--graphml`
writes the exposure subgraph (owner, E₀, E₁ and E₂ with level attributes) for Gephi.

### 7.5 Filling the data gap

`targets --need follows --for-media CODE…` (or `--for-owner`) limits the target list to the E₁
users of the given posts, ranked by score as usual. `browse` then collects their follower lists, and
running `ingest` + `analyze activation` again gives better coverage.

## 8. Dependencies

New optional extra `analysis = ["networkx>=3"]` (networkx is already in `export`), used for Louvain
and GraphML. Cosine similarity runs in plain Python (§6.2), and the LLM client uses only `urllib`.
Without networkx, `communities --method components` still works, and Louvain and `--graphml` print
an install hint.

## 9. Tests

- **comments:** a fake llama server (`http.server` in a thread) returns fixed or invalid answers.
  Tests cover rendering and truncation, the prompt hash changing when the template changes, resume
  (only missing ratings are sent), skipping emoji-only comments, and storing unparseable answers as
  `error`.
- **communities:** a hand-built six-user graph with two obvious groups gives exact cosine values and
  two communities. Further tests: hub pruning removes a shared hub, users below `min_features` are
  left out, and the components and Louvain results agree on the clean case.
- **whitelist:** see §2.4.
- **comments (replies):** a reply with a captured parent gets `relevance_parent` with the parent's
  text in the prompt, and a reply whose parent is missing stores `skipped`.
- **activation:** a small fixture graph with known E₀, E₁ and E₂ checks the multiplicity, the
  crosslink count and density, owner exclusion, the E₀ overlaps, the `--per-post` overlap, the
  coverage numbers, and that `--history` pairs two runs with the same seed definition.
- All tests use the existing `conftest.py` pipeline fixtures, so they run on a real (small) stage 3
  dataset.

## 10. Phases

| # | Content | Effort |
|---|---|---|
| 0 | Whitelist post-pass in `restructure`, `post_whitelist.txt`, `--suggest-whitelist`, `--no-whitelist`, with tests; review the list, then `check --update` | 0.75 d |
| 1 | Package skeleton, `analysis.toml` loading, `04_analysis.sqlite` store, `analyze` CLI group, `report` | 0.5 d |
| 2 | `activation` (pure SQL plus Python sets, no new dependency) including owner audience and `--history`, with tests | 1.25 d |
| 3 | `targets --for-media/--for-owner` (§7.5) | 0.25 d |
| 4 | `comments`: LLM client, grammar, three prompts, resume, `--dry-run`, with tests | 1 d |
| 5 | Trial run on about 200 comments, a labelled sample, the agreement report, prompt tuning | 0.5 d + labelling |
| 6 | `communities`: vectors, blockwise cosine, threshold sweep, Louvain, GraphML, with tests | 1.5 d |
| 7 | README section, full comment run | 0.25 d + runtime |

Activation comes first because it has no external dependency and directly shows how much
follower-list collection is still needed.

## 11. Decisions

| # | Question | Decision |
|---|---|---|
| 1 | Which posts are analysed? | Only posts by official GSF accounts. A whitelist filter in `ingest`/`restructure` drops all others (§2). Sentiment is always rated towards the GSF and its participants. |
| 2 | Do the post owner's followers count? | Yes, as a separate level, E₀ (owner audience, §7.1). |
| 3 | Combined activation score? | Not needed. The command runs repeatedly, and the change between runs is compared with `report --history` (§7.2). |
| 4 | What is a reply's relevance judged against? | Both: `relevance` against the post, and `relevance_parent` against the parent comment if it was captured (§5.1). |

Still open: the **content of the whitelist**. `--suggest-whitelist` proposes accounts by name, but
which of them are official GSF accounts has to be confirmed by hand.
