# HAR Analyzer – how it works

The HAR Analyzer turns browser network captures (`.har` files) of Instagram sessions into a SQLite
dataset of accounts, posts, comments, likes and follows, and runs three analyses on it: it rates
comments with a local language model, groups accounts into communities, and measures how far a
post reached through the follow graph.

This documentation explains every step **with one small synthetic dataset** whose outcome is known
in advance. Every number in these pages comes from running the real commands on it, and
`tests/test_synthetic.py` checks those numbers on every test run.

![Pipeline](figures/pipeline.svg)

Each stage reads the store of the stage before it and writes one store of its own. A change in a
later stage (a new rule, another whitelist, other analysis settings) only needs that stage to run
again. The HAR files, which are large and contain session cookies, are read once.

| Store | Written by | Rebuilt? |
|---|---|---|
| `data/01_frames.sqlite` | `frames` | Grows: files and responses already seen are skipped |
| `data/02_filtered.sqlite` | `filter` | Grows; rebuilt when the rules change |
| `data/03_dataset.sqlite` | `restructure` | **Rebuilt from scratch every time** – same input, same dataset |
| `data/04_analysis.sqlite` | `analyze …` | **Never rebuilt** – every run is kept, so runs can be compared |

## Chapters

1. [The example dataset](01-example.md) – who is in it, and how to run it yourself
2. [Stage 1: frames](02-frames.md) – from HAR entries to deduplicated API responses
3. [Stage 2: filter](03-filter.md) – which responses are kept, and why
4. [Stage 3: the dataset](04-dataset.md) – tables, merging, the whitelist, mentions and times
5. [Comment rating](05-comments.md) – emoji rules, five questions and the target of a comment
6. [Communities](06-communities.md) – accounts with similar surroundings
7. [Activation](07-activation.md) – who a post reached, directly and one step further
8. [Exports and checks](08-exports.md) – CSV, GraphML, media files, the viewer bundle, the regression check
9. [Reference](09-reference.md) – all commands, settings, and the limits of the data

The command-line usage is in the [project README](../README.md); the design notes are in
`IMPLEMENTATION_PLAN.md` and `ANALYSIS_PLAN.md`.
