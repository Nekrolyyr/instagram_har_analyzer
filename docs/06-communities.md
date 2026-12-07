# 6. Communities

`har-analyzer analyze communities` groups accounts whose **surroundings** look alike: they follow
the same accounts, are followed by the same accounts, engage with the same posts and mention the same
people. Two accounts do not need to be connected to each other to end up in one community.

![Similarity graph of the example](figures/similarity.svg)

## Step 1: describe every account by its features

Each account gets a list of features, with a weight:

| Feature | Comes from | Weight |
|---|---|---|
| follows X | `follows` | 1 |
| followed by X | `follows` | 1 |
| engaged with post P | likes, reposts, comments | 1 per like; a comment counts 1 + 2 × sentiment / 5 |
| engages with @owner | the same, summed per owner of the posts | half of the above |
| mentions X | `mentions` | ½ per mention |

The comment weight makes a friendly comment count more than a like and a hostile one count
*against*: ❤️ (+5) counts 3, fede's tag (+3) counts 2.2, troll's 🤡 (−5) counts −1.

The features of the example (`m:` posts and `w:` owners combine likes and comments):

| Account | follows | followed by | post | engages with | mentions |
|---|---|---|---|---|---|
| anna | gsf_main | | GSFPOST0001 4 (like + ❤️), *NEWSCOLLAB3 1* | gsf_main 2, *daily_news ½* | |
| ben | gsf_main | zoe | GSFPOST0001 4, *NEWSCOLLAB3 1* | gsf_main 2, *daily_news ½* | |
| cara | gsf_main | | GSFPOST0001 1 (like only), *NEWSCOLLAB3 1* | gsf_main ½, *daily_news ½* | |
| dan | gsf_main | | GSFPOST0001 4 (like + reply), *NEWSCOLLAB3 1* | gsf_main 2, *daily_news ½* | anna |
| elio | gsf_italia | | GSFREEL0002 7 (like + 2 comments), *NEWSCOLLAB3 1* | gsf_italia 3½, *daily_news ½* | gina |
| fede | gsf_italia | | GSFREEL0002 3.2 (like + tag), *NEWSCOLLAB3 1* | gsf_italia 1.6, *daily_news ½* | |
| gina, ugo | gsf_italia | | GSFREEL0002 4, *NEWSCOLLAB3 1* | gsf_italia 2, *daily_news ½* | |
| gsf_main | | anna, ben, cara, dan | | | gsf_italia |
| gsf_italia | | elio, fede, gina, ugo | | | |
| troll | | | GSFPOST0001 −1, GSFREEL0002 −1 | gsf_main −½, gsf_italia −½ | |
| zoe | ben | | | | |

(`@foreign_ministry` is not an account in the dataset, so tagging it is no feature.)

## Step 2: drop what everybody has

The features in *italics* – "liked NEWSCOLLAB3" and "engages with @daily_news" – are shared by 8 of
the 12 accounts. A feature shared by more than `max_df` of all accounts (here 50 %) is a **hub** and
is removed: it says nothing about who belongs together. Kept, it would connect every harbour fan with
every piazza fan.

```
12 users with features, 2 hub features dropped, 11 users with >= 2 features
```

An account needs at least `min_features` = 2 features left to be compared at all. zoe has one
("follows ben") and is left out for now.

## Step 3: compare

The remaining features are weighted so that rare ones count more (a feature 4 accounts share says
more than one 5 share), and each account's list is scaled to length 1. The similarity of two
accounts – the *cosine* – is then simply the sum over the features they share of their two weights:

* **1** – the same features in the same proportions (gina and ugo: 1.000),
* **0** – nothing in common (any harbour fan with any piazza fan),
* **below 0** – one engages positively, the other negatively with the same posts (troll with the fans).

In the harbour group, ben and cara are the least alike (0.719): ben has a feature cara lacks
("followed by zoe") and commented, which gives ben's post feature 4 times cara's weight. anna and dan
are almost the same (0.956): both commented with +5; dan only adds "mentions anna".

Only pairs that share a feature are compared at all, so this stays fast for large datasets.

## Step 4: threshold and grouping

Pairs at or above the threshold (default 0.5) are linked; the linked groups are the communities.
Which threshold? A sweep shows what each would give, without storing anything:

```
$ har-analyzer analyze communities --threshold 0.3,0.5,0.7,0.9
Threshold sweep (louvain, 11 eligible users)
  threshold     edges  communities  largest  clustered  modularity
       0.30        12            2        4          8       0.496
       0.50        12            2        4          8       0.496
       0.70        12            2        4          8       0.496
       0.90         7            1        4          4       0.239
```

Up to 0.7 nothing changes: the lowest link inside a group is 0.719, and between the groups there is
none. At 0.9 the harbour group falls apart – only anna–dan (0.956) remains, and two accounts are
below the minimum community size of 3 – while the piazza group (all ≥ 0.969) survives.

Two methods group the linked accounts:

* `components` – everything connected by a chain of links is one community. Simple to explain, but a
  long chain can join groups that have little in common.
* `louvain` (default) – looks for groups that are much more connected inside than between each
  other, and cuts long chains. It is randomised; a fixed `seed` keeps runs reproducible.

In the example both give the same two groups.

## Step 5: accounts with a single link

zoe was left out (one feature). Accounts that are linked to **exactly one other account** in the
whole user graph – *leaves* – often have too few features to be compared. With `absorb_leaves`
(default on), an unclustered leaf joins the community of its only neighbour:

```
Communities run #5 - louvain, threshold 0.5: 2 communities, 8 of 11 eligible users clustered
  (1 users with fewer than 2 features left out); 1 leaves added to the community of their only neighbour
  #1       4 users + 1 leaves, density 1.0, sentiment +5.00
       anna, ben, cara, dan
       post GSFPOST0001; engages with @gsf_main; follows @gsf_main; followed by @zoe; mentions @anna
  #2       4 users, density 1.0, sentiment +4.60
       elio, fede, gina, ugo
       post GSFREEL0002; engages with @gsf_italia; follows @gsf_italia; mentions @gina
```

zoe is in community #1 with `absorbed_via = ben`. A leaf is not absorbed when it is a studied or very
large account, or when its comments on its neighbour's posts are hostile on balance. With
`--no-absorb` (run #4) zoe stays outside.

Not in any community: **gsf_main** and **gsf_italia** (nobody else is followed by the same people),
and **troll** (negative similarity to everyone).

## What a community is described by

| Field | #1 | #2 | Meaning |
|---|---|---|---|
| size | 4 | 4 | accounts clustered by similarity (absorbed leaves not counted) |
| n_absorbed | 1 | 0 | leaves added |
| density | 1.0 | 1.0 | share of member pairs that are linked (all 6 of 6) |
| mean sentiment | +5.00 | +4.60 | average sentiment of the members' comments: (5+5+3+5+5)/5 for #2 |
| top features | post GSFPOST0001, engages with @gsf_main, … | post GSFREEL0002, … | what the members have in common, strongest first |

`--graphml FILE` writes the similarity graph with a `community` attribute for Gephi.

## Names

`analyze name-communities` (or `analyze communities --name`) asks the local model for a name. The
prompt shows up to 15 best-connected members – those with a biography first – and the shared
features; the posts are shown with their author and caption:

```
Members of one community (username | name | category | biography):
@anna | Anna | - | Sailing club Genoa
@ben | Ben | - | -
@cara | Cara | - | -
@dan | Dan | - | -
@zoe | Zoe | - | -
What its members have in common: post by @gsf_main: "Day 1: we set sail! Follow @gsf_italia. …"; engages with @gsf_main; …
```

The model writes a line of reasoning and then `Name: …`. Communities are named largest first, and
each prompt lists the names already given, so no name repeats:

```
$ har-analyzer analyze name-communities
  #1       4 users  Genoa Sailing Club
  #2       4 users  Palermo Choir
Run #5: 2 communities named, 0 without a name, 0 named before
```

The names are orientation for the viewer, not results: they are not checked against hand labels.
