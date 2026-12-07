# 5. Comment rating

`har-analyzer analyze comments` rates every comment on up to three scales from −5 to +5:

* **sentiment** – the attitude towards the flotilla (the subject of the study),
* **relevance** – how much the comment is about the post,
* **relevance to the parent** – for replies: how much the reply is about the comment it answers.

The model runs locally behind llama.cpp's `llama-server`; no text leaves the machine. Results go to
`data/04_analysis.sqlite`. Settings and prompts are in `analysis.toml`
(`analyze comments --write-config` writes all defaults).

## Sentiment in three steps

One question ("is this comment for or against the flotilla?") mixes two things up: how friendly the
comment is, and *whom* it talks to. "Shame on the government" is hostile in tone but supports the
flotilla. The sentiment is therefore built in steps:

![The sentiment steps](figures/sentiment-steps.svg)

**Step 0 – rules, no model.** A comment without words (only emojis and `@tags`) gets a fixed score:
hearts, applause, prayer hands and the Palestinian flag +5; sad faces +3; laughing −3; clowns, poo,
vomit −5; the Israeli flag −5 (but −5 turns into +5 when the flag stands next to 🖕 or 💩); a comment
that only tags a government, politician or institution +3, because the posts ask people to do
exactly that. Mixed signals (👏👏🤣🤣) go to the model.

**Step 1 – base sentiment.** Five questions, each answered 1, 0 or −1: is it positive, how does the
writer feel about whom the comment addresses, good or ill wishes, respect or contempt, approval.
The sum is the base, −5 … +5.

**Step 2 – target.** Whom is it about or said to? A: the flotilla, B: politicians, C: Israel,
D: another outside group (media, UN), E: another group on the flotilla's side. For B, C and D the
sign of the base is reversed. With the default `flip_mode = "soft"`, an unsure answer (say 60 % A,
40 % B) pulls the score towards 0 instead of flipping it completely.

## The ten comments of the example

| Comment | By | Step 0 | Steps 1 + 2 | Sentiment |
|---|---|---|---|---|
| "❤️❤️" | anna | positive | – | **+5** |
| "👏🙏 @me_viewer" | ben | positive (the tag is a private account) | – | **+5** |
| "🤡🤡" | troll | hostile | – | **−5** |
| "@anna 🙏" (reply) | dan | positive | – | **+5** |
| "🇵🇸🇵🇸" | elio | positive | – | **+5** |
| "@foreign_ministry" | fede | tags an official only | – | **+3** |
| "Forza ragazzi, we are with you!" | gina | has words | 1+1+1+1+1 = +5, target A → keep | **+5** |
| "Shame on the government for doing nothing @foreign_ministry" | ugo | has words | −1−1−1−1−1 = −5, target B → flip | **+5** |
| "🙏 @gina" | elio | positive | – | **+5** |
| "💩" | troll | hostile | – | **−5** |

Eight scores come from rules; only gina's and ugo's comments are sent to the model. What is stored
for ugo's comment (`comment_ratings.raw_output`) shows the flip:

```json
{"answers": [-1.0, -1.0, -1.0, -1.0, -1.0], "base": -5.0, "target": "politicians",
 "target_p": {"gsf": 0.0, "politicians": 1.0, "israel": 0.0, "outside": 0.0, "support": 0.0},
 "flip": true, "sign": -1.0}
```

How a tagged account counts is decided by its name and profile: `foreign_ministry` matches the
pattern for governments and institutions ("minist", "foreign"), anna and gina are private accounts.
The step-2 prompt also lists the tagged accounts, so the model sees whom ugo addresses:

```
Comment under an Instagram post by @gsf_italia, an account of the Global Sumud Flotilla (a boat mission to Gaza): "Shame on the government for doing nothing @foreign_ministry"
Accounts tagged in the comment (a comment that tags an account usually speaks to it):
- @foreign_ministry: government, politics or institution
Ignore whether the comment is friendly or hostile. Who is it mainly about, or who is it said to? …
A: the flotilla, its participants or the account that posted
B: politicians or governments (not Israel's)
…
Answer with one letter.
```

`analyze comments --dry-run` prints these prompts without calling the model. Neither step shows the
post caption: a supportive caption pulled every comment upwards.

## Scores from probabilities

The model is not asked to *write* an answer. The server returns the probability of each possible
first token, and the score is the probability-weighted average: if the model gives "1" 70 % and "0"
30 %, the answer counts 0.7. Small models answer "5" to almost everything when sampled, but their
probabilities still rank comments correctly. The share of probability that falls on valid answers
must be at least 5 % (`min_number_mass`), otherwise the rating is stored as an error. The keyword
model of the example always gives one answer with probability 1, so every score is a whole number.

## Relevance

Relevance asks one question per comment with the post caption. Comments without words are not
sent; they are stored as *skipped*:

| Scale | ok | skipped | Note |
|---|---|---|---|
| sentiment | 10 | 0 | 8 by rule, 2 by the model |
| relevance | 2 | 8 | "no letters" |
| relevance to the parent | 0 | 1 | dan's reply has no letters either |

```
$ har-analyzer analyze comments
10 comments selected, 21 ratings missing (4 for the model, 17 by rule or skipped)
Comment rating run #2: 12 ok (8 sentiment scores by rule), 0 errors, 9 skipped
```

## Resumable, and tied to the prompt

Every rating is stored under (comment, scale, **prompt hash**). The hash covers the prompt text, the
rules and the model settings. A second run finds nothing missing:

```
10 comments selected, 0 ratings missing (0 for the model, 0 by rule or skipped)
```

An interrupted run (Ctrl+C, server gone) continues where it stopped. Editing a prompt changes its
hash, so exactly the comments rated with the old prompt are rated again; the old ratings stay in the
database. `v_comment_scores` shows, per comment, the score of the most recently used prompt.

`analyze report` summarises the current prompts:

```
Comment ratings (current prompts; 10 comments in the dataset)
  sentiment         ok     10  error     0  skipped     0  mean +2.80  prompt f23ab834f6e47c1c
                    -5:2 +3:1 +5:7
  relevance         ok      2  error     0  skipped     8  mean +4.00  prompt bcb5af4906d07221
                    +4:2
  relevance_parent  ok      0  error     0  skipped     1  mean -  prompt 10326e3c94e68de4
```

## Checking the model against people

Scores are only worth reporting if they agree with human judgement.

1. `analyze comments --export-sample data/label_sample.csv` writes a sample of comments *with words*
   – here gina's and ugo's – without the model's scores. The sample is drawn evenly across writing
   systems (Arabic, Latin, other) and posts, so a small language is not drowned by the largest thread.
2. A person fills in `human_sentiment` and `human_relevance`. In the walkthrough: both sentiments +5;
   relevance 4 for gina and 2 for ugo.
3. `analyze report --agreement data/label_sample.csv` compares:

```
sentiment: n=2  MAE=0.00  exact=100%  same class=100%  Spearman=-
    human \ model     -     0     +
                -      0     0     0
                0      0     0     0
                +      0     0     2
    (fewer than 30 labelled comments – numbers are not reliable yet)
relevance: n=2  MAE=1.00  exact=50%  same class=100%  Spearman=-
    …
```

*MAE* is the average distance between person and model (ugo's relevance: |2 − 4| = 2, gina's 0,
average 1.00). *Same class* compares only the sign (−, 0, +). *Spearman* asks whether the two rank
the comments in the same order; it needs at least three comments. For the real data, the README
lists the agreement of the step-wise sentiment on 173 held-out hand-labelled comments.
