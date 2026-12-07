# 7. Activation

`har-analyzer analyze activation` measures how far one post – or a set of posts – reached through
the captured follow graph: who interacted with it, and whose followers those people are.

![Activation of GSFPOST0001](figures/activation.svg)

## The levels

For a set of posts (`--media CODE…`, `--owner USERNAME…` = all posts they own or co-authored, or
`--all`):

| Level | Who | GSFPOST0001 |
|---|---|---|
| **authors** | owners and co-authors of the posts | gsf_main |
| **E0 – owner audience** | captured followers of the authors | anna, ben, cara, dan |
| **E1 – primary** | liked, commented on or reposted one of the posts (authors excluded) | anna, ben, cara, dan (likes) + troll (comment) |
| **E2 – secondary** | captured followers of E1 accounts that are not in E1 themselves | zoe (follows ben) |

E0 is not a ring around the others: people who interact are often followers already. The numbers
therefore split E1 into "already in the audience" (anna, ben, cara, dan) and "from outside" (troll),
and E2 into "already in the audience" and "new" (zoe).

```
$ har-analyzer analyze activation --media GSFPOST0001
  posts                                     1
  authors                                   1
  owner_audience                            4
  owner_audience_reported              50,000
  owner_audience_coverage               0.01%
  primary                                   5
  primary_in_audience                       4
  primary_outside_audience                  1
  primary_internal_follows                  0
  primary_with_follower_list                1
  primary_follow_coverage              20.00%
  primary_followers_coverage            0.00%
  secondary_observed                        1
  secondary_new_audience                    1
  secondary_estimated                     120
  secondary_via_2plus                       0
  secondary_mean_via                      1.0
  crosslinks                                0
  crosslink_density                         -
  activation_users                          6
  activation_share                     46.15%
```

| Metric | Value | Read as |
|---|---|---|
| owner_audience_reported / coverage | 50 000 / 0.01 % | Instagram says gsf_main has 50 000 followers; 4 were captured |
| primary_internal_follows | 0 | no E1 account follows another E1 account |
| primary_with_follower_list | 1 of 5 = 20 % | only ben's follower list was captured – E2 can only be found through him |
| primary_followers_coverage | 0 % | of E1 accounts with a known follower count (anna: 120), how many followers were captured (0) |
| secondary_estimated | 120 | the sum of the known follower counts of E1 – an upper bound that ignores overlap |
| secondary_via_2plus, mean_via | 0, 1.0 | how many E1 accounts lead to each E2 account: zoe is reached through ben only |
| crosslinks | 0 | follow edges among E2 accounts; with one E2 account there can be none |
| activation_users / share | 6, 46 % | everyone in E0, E1 or E2, out of the 13 accounts in the dataset |

There is deliberately no combined "reach score". Every number is a **lower bound**: it grows when more
follower lists are collected.

## Watching it grow

A run is stored with its seed definition (here `owner:gsf_main`), so runs over a growing dataset can
be compared. The walkthrough runs it once on day 1 only and once after day 2:

```
$ har-analyzer analyze report --history activation --owner gsf_main
Activation history - owner:gsf_main (2 runs)
  metric                                  #1            #6        change
  posts                                    1             2            +1
  authors                                  1             2            +1
  owner_audience                           4             4            +0
  owner_audience_reported            4.9e+04       5.9e+04        +1e+04
  primary                                  5             9            +4
  primary_in_audience                      4             4            +0
  primary_outside_audience                 1             5            +4
  secondary_observed                       1             1            +0
  activation_users                         6            10            +4
  activation_share                      0.75        0.7692      +0.01923
  …
```

What changed between the runs:

* Day 2 brought `NEWSCOLLAB3`, co-authored by gsf_main, so `--owner gsf_main` now has 2 posts and 2
  authors (gsf_main and daily_news). The reported audience adds daily_news's 9 000 followers, and
  gsf_main itself went from 49 000 to 50 000.
* All eight fans liked NEWSCOLLAB3: primary grows from 5 to 9. The four piazza fans do not follow
  gsf_main or daily_news (as far as captured), so "outside the audience" grows from 1 to 5.
* The share went from 6 of 8 accounts (day 1) to 10 of 13.

The coverage rows of the history tell whether a change comes from real reach or just from newly
collected lists. The intended loop for the real data: select the primary accounts whose follower lists
are missing (`targets --need follows --for-owner …`), collect them (`browse`), `ingest`, and run
activation again.

## Per post

`--per-post` adds one result per post and, for up to 100 posts, how much their E1 and E2 overlap:

```
Per post            primary  secondary  new_audience  crosslinks
  NEWSCOLLAB3             8          1             1           0
  GSFPOST0001             5          1             1           0
```

`--out FILE.json` writes all numbers; `--graphml FILE` writes the accounts of all levels with their
follow edges (attribute `level`: author, audience, primary, secondary).

`--owner` and `--media` take usernames and shortcodes; an unknown one stops with an error
(`users not in the dataset: …`). `[activation]` in `analysis.toml` sets what counts as primary
(likes, comments, reposts; optionally accounts mentioned in the comments).
