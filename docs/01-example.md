# 1. The example dataset

All examples in this documentation use one synthetic dataset (`tests/synthetic/`). It is as small
as possible, but every stage has something to do in it, and for every result the right answer is
obvious. All names, ids and texts are invented.

![The accounts of the example](figures/example-network.svg)

## The story

| Account | Role | What it shows |
|---|---|---|
| **gsf_main** | studied account, 50 000 followers | owner of the post `GSFPOST0001` |
| **gsf_italia** | studied account, 12 000 followers, called **gsf_italy** in the first capture | renamed accounts, owner of the reel `GSFREEL0002` |
| **daily_news** | news account, *not* studied, 9 000 followers | its solo post `NEWSSOLO004` is dropped, its joint post with gsf_main, `NEWSCOLLAB3`, is kept |
| **anna, ben, cara, dan** | the "harbour" fans of gsf_main | follow it, like its post, comment with emojis; dan replies to anna |
| **elio, fede, gina, ugo** | the "piazza" fans of gsf_italia | follow it, like its reel; gina and ugo write real sentences |
| **troll** | hostile | "🤡🤡" under gsf_main's post, "💩" under gsf_italia's reel |
| **zoe** | a follower of ben, nothing else | an account with a single link |
| **me_viewer** | the logged-in account that made the captures | must disappear everywhere |

All eight fans also liked `NEWSCOLLAB3`. Because everybody did it, that like says nothing about who
belongs together – the communities step has to ignore it.

## The two captures

| File | Time of capture | Content |
|---|---|---|
| `day1.har` | 2026-09-03 | gsf_main's profile and post, its likers, comments and a reply, follower lists, the old name gsf_italy – plus noise: an image, a script, a logging call, the viewer's own like, ads, the home feed, an unknown query, an error page |
| `day2.har` | 2026-09-05 | gsf_italia's profile (new name) and reel with its comments and likers, daily_news and both its posts, a newer copy of gsf_main's post, the same likers list as on day 1 |

Each HAR entry exists for one behaviour; `tests/synthetic/dataset.py` names it in a comment next to
the entry (`# -> COMMENTS delivered in two NDJSON parts …`).

## Settings for a tiny dataset

The project gets this `analysis.toml`:

```toml
[llm]
url = "http://127.0.0.1:8089"     # the keyword model, see below
model_label = "synthetic-keyword-model"

[communities]
max_df = 0.5         # 12 users: the default 0.05 would treat every shared feature as a hub
min_size = 3

[viewer]
min_community_size = 3
```

With only 12 users, the default hub limit (a feature shared by more than 5 % of the users is
ignored) would remove *everything* two users could have in common. Chapter 6 shows the effect.

## The keyword model

Two steps ask a language model: comment rating and community names. A real model gives slightly
different answers from version to version, so the example uses a stand-in,
`tests/synthetic/fake_llm.py`, that speaks the same HTTP protocol as llama.cpp's `llama-server`
and answers by keyword, always with probability 1:

| Question | Answer |
|---|---|
| sentiment questions ("Answer with 1, 0 or -1") | −1 if the comment says "shame", otherwise 1 |
| target ("Answer with one letter") | B (politicians) if the comment says "government", otherwise A |
| relevance | 4 |
| community name | from the biographies: "Genoa Sailing Club", "Palermo Choir" |

This tests everything around the model – prompts, probabilities, scores, storage – but not the
quality of a real model. That is measured with hand labels (chapter 5).

## Run it yourself

```bash
.venv/Scripts/python tests/synthetic/walkthrough.py C:/temp/synthetic
```

builds the project in an empty folder, starts the keyword model and runs 39 steps – every command
that works offline – one after the other. Each step's output goes to `walkthrough.md` in that folder.
The output shown in these pages is copied from there (paths and clock times removed).

```bash
.venv/Scripts/python -m pytest tests/test_synthetic.py
```

runs the same steps in-process (about 3 seconds) and checks the results table by table.

Not run, because they contact Instagram: `targets` + the console collector and `browse`
(enrichment), and `media` without `--no-direct --no-browser`. `ingest --media` is not offline
either: it requests the post pages from instagram.com before it falls back to the HAR files.

## The steps in order

| # | Command | Chapter |
|---|---|---|
| 1–4 | `frames source/day1.har`, `filter`, `restructure`, `check` | 2, 3, 4, 8 |
| 5 | `analyze activation --owner gsf_main` (day 1 only) | 7 |
| 6–8 | `ingest` (day 2 is new), `frames` (nothing new), `check` | 2–4, 8 |
| 9–11 | `inspect rules`, `inspect unknown --samples`, `restructure --suggest-whitelist` | 3, 4 |
| 12–17 | `analyze comments` (dry run, run, run again, sample, hand labels, agreement) | 5 |
| 18–22 | `analyze communities` (sweep, components, Louvain), `analyze name-communities` | 6 |
| 23–25 | `analyze activation` (both captures, history, one post) | 7 |
| 26–28 | `analyze export-graph` (twice), `analyze report` | 5, 8 |
| 29–34 | `export` csv, pseudonymised csv, parquet, graphml; `media --from-har`; `export --format viewer` | 8 |
| 35–39 | `restructure --no-whitelist`, `check --update`, `restructure`, `check` (fails on purpose), `check --update` | 4, 8 |
