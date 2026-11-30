"""``analysis.toml``: LLM settings, editable prompts and analysis parameters.

The defaults below are the documented config file itself. ``analyze comments --write-config``
writes them out; a user file only needs the keys it changes (tables are merged key by key).
"""

import copy
import tomllib
from pathlib import Path

DEFAULT_TOML = '''\
# har-analyzer analysis settings. Only keys that differ from the defaults are needed.

[llm]
url = "http://127.0.0.1:8080"     # llama.cpp llama-server
model_label = "bloomz-1b7-q8_0"   # stored with every result; not sent to the server
temperature = 0.0
n_predict = 4
timeout_s = 60
parallel = 2                       # concurrent requests; match llama-server --parallel
max_caption_chars = 600            # bloomz has a 2048-token context
max_comment_chars = 500
# expected: probability-weighted mean over the number tokens the model would answer (-5 … 5, with
#           decimals). bloomz-1b7 almost always answers "5", but its probabilities still rank
#           hostile below supportive comments – use this with small models.
# argmax:   the single answer, restricted to -5 … 5 by the grammar below.
scoring = "expected"
# Wraps every rendered prompt; {prompt} is replaced. "{prompt}" sends it as plain text (bloomz).
# Chat models need their chat template, e.g. Qwen (ChatML):
# prompt_format = "<|im_start|>user\\n{prompt}<|im_end|>\\n<|im_start|>assistant\\n"
prompt_format = "{prompt}"
n_probs = 40                       # expected: how many candidate tokens to request
min_number_mass = 0.05             # expected: less probability on numbers than this = error
# argmax only. The optional leading space matters: the model writes its answer as " 5" / " -5"
# tokens, and without the space they are blocked.
grammar = 'root ::= " "? ("0" | "-"? [1-5])'

[comments]
subject = "the Global Sumud Flotilla and its participants"
skip_without_letters = true        # relevance: emoji-only / @mention-only comments are not sent (stored as skipped)
batch_size = 50                    # commit results every N ratings

# Sentiment towards the GSF in three steps (ANALYSIS_PLAN.md 5.8):
#   0. rules: emoji-only and @mention-only comments get a fixed score, the model is not asked;
#   1. base sentiment: the five questions below, each answered 1 / 0 / -1, summed to -5 … 5;
#   2. target: whom the comment is about or said to (bios of the tagged accounts as context). For
#      the targets in [comments.sentiment.flip] the sign of the base sentiment is reversed.
# Placeholders: base_template {context} {comment} {question};
#               target_template {context} {poster} {poster_name} {caption} {comment} {tagged}
# Neither step shows the post caption: a supportive caption pulls every comment upwards (5.7), and
# captions such as "Tell your government to act" pulled plain insults towards B (5.8).
[comments.sentiment]
context = "The Global Sumud Flotilla is a civilian boat mission that tries to bring aid to Gaza and break the Israeli blockade."
# "Answer 0 if …": without it, questions and plain information ("Any updates?") came out positive.
base_template = """{context}
Instagram comment under a post by the flotilla: "{comment}"
{question}
Answer 0 if the comment does not clearly show it. Answer with 1, 0 or -1 only."""
questions = [
    "Is this comment positive (1), neutral (0) or negative (-1)?",
    "How does the writer feel about the person or group the comment is mainly directed at: positively (1), neutral (0) or negatively (-1)?",
    "Does the writer wish that person or group well, for example by praying for, thanking or encouraging them (1), neither (0), or wish them harm, failure or punishment (-1)?",
    "Does the writer show respect or admiration (1), neither (0), or contempt, mockery or insults (-1) towards that person or group?",
    "Does the writer approve of what that person or group is doing (1), neither (0), or disapprove of or condemn it (-1)?",
]
# No {context} here and "Ignore whether … friendly or hostile": with the supportive context line
# Qwen answered "not the flotilla" for most insults of the flotilla, and the flip made them +5 (5.8).
target_template = """Comment under an Instagram post by @{poster}, an account of the Global Sumud Flotilla (a boat mission to Gaza): "{comment}"
{tagged}
Ignore whether the comment is friendly or hostile. Who is it mainly about, or who is it said to? "You" usually means the flotilla's participants, but a comment that names or tags someone else is usually about them.
A: the flotilla, its participants or the account that posted
B: politicians or governments (not Israel's)
C: Israel, its government or army
D: another outside group, e.g. the media, the UN or the world
E: another group on the flotilla's side, e.g. Palestinians or the people of Gaza
Answer with one letter."""

# soft: score = base * (P(keep) - P(flip)) over the target answers – an unsure target pulls the score
#       towards 0 instead of flipping it (better on the hand labels and steadier between runs, 5.8);
# hard: the sign of the base is reversed when the most likely target is set to flip.
flip_mode = "soft"

# true = the sign of the base sentiment is reversed for comments directed at this target
[comments.sentiment.flip]
gsf = false
politicians = true
israel = true
outside = true
support = false

# Step 0. Scores -5 … 5; the emoji classes are in analysis/comments/rules.py.
[comments.sentiment.rules]
enabled = true
positive = 5                       # ❤️ 👏 🙏 🇵🇸 💪 🕊 🍉 …
sympathy = 3                       # 😢 💔 😭 🥺 … only: sad about what happens to the flotilla
hostile = -5                       # 🤡 💩 🤮 🖕 👎 🐀 … (also 💩 next to 🇵🇸)
mocking = -3                       # 😂 🤣 💀 … only: laughing at the post
israel_flag = -5                   # 🇮🇱 alone or with hearts; 🇮🇱 with 🖕 💩 😡 scores the opposite
anger_base = -5                    # 😡 🤬 only: step 1 skipped with this base, step 2 decides at whom
tag_official = 3                   # only tags a government, politician, institution or public account
tag_israel = -3                    # only tags Israeli (and private) accounts (with 🖕 💩 😡: the opposite)
tag_private = 0                    # only tags private accounts: shares the post
official_accounts = []             # usernames to count as official in addition to the name patterns
israel_accounts = []               # usernames to count as Israeli in addition to the name patterns

# Placeholders: {subject} {poster} {poster_name} {caption} {comment} {parent_comment}
# Put the parts shared by many comments (caption) first: llama.cpp caches the common prefix.
# A prompt with 'labels' is scored by the probabilities of those answer words (first token, matched
# by prefix), score = sum(p * value) / sum(p); without 'labels' the answer is a number (see scoring).
# A prompt table in analysis.toml replaces the default table completely (template and labels).
[comments.prompts.relevance]
template = """Post by @{poster}: "{caption}"
Comment: "{comment}"
On a scale from -5 (completely unrelated) to +5 (directly about the post), how relevant is the comment to the post?
Answer with one number."""

# Replies only (the parent comment must be in the dataset).
[comments.prompts.relevance_parent]
template = """Comment: "{parent_comment}"
Reply: "{comment}"
On a scale from -5 (completely unrelated) to +5 (directly answers it), how relevant is the reply to the comment?
Answer with one number."""

# Replies only, off by default: does the reply agree with the comment it answers? Used by the viewer
# export for the sentiment between communities (replies), instead of the sentiment towards the GSF.
[comments.prompts.stance_parent]
enabled = false
template = """Comment: "{parent_comment}"
Reply: "{comment}"
Does the reply agree or disagree with the comment?"""
labels = { agree = 5, disagree = -5 }

[communities]
threshold = 0.5
min_features = 2                   # users with fewer (non-hub) features are left out
# Leaves of the user graph (one linked account) that are not clustered themselves join the community of
# that account – the same leaves, found the same way, as the viewer export absorbs (whitelist accounts
# and influencers above [viewer] influencer_min are never absorbed).
absorb_leaves = true
max_df = 0.05                      # drop features shared by more than 5 % of the users (hubs)
# A comment counts 1 + comment_sentiment * sentiment / 5 (sentiment -5 … +5, unrated: 1). With 2 a hostile
# comment (-5) counts -1: it pushes the commenter away from the users who engage positively with the same
# post or owner. 0 counts every comment as 1, like a like.
comment_sentiment = 2.0
method = "louvain"                 # components | louvain
min_size = 3                       # smaller groups are reported as unclustered
seed = 42                          # Louvain is randomised; fixed for reproducible runs

# 'analyze name-communities' (or 'analyze communities --name'): the LLM names every community after
# the profiles of its best connected members. The viewer shows these names (and falls back to words
# from the members' biographies). Placeholders: {subject} {members} {features} {taken}
# The model writes one line of reasoning first and the name on a last line "Name: …": asked for the
# name alone, Qwen2.5-7B called nearly every community "Global Sumud Flotilla Advocates/Supporters".
[communities.naming]
members = 15                       # members with the most similarity edges (those with a biography first)
max_bio_chars = 150                # biography length per member (the prompt must fit the context)
max_name_chars = 40                # longer names are cut at a word boundary
n_predict = 90
template = """Instagram accounts in the network around {subject} were grouped into communities by whom they follow, who follows them and which posts they engage with. Every community is part of this network, so its support for Palestine or the flotilla does not tell it apart from the others.
Members of one community (username | name | category | biography):
{members}
What its members have in common: {features}
{taken}What sets this community apart from the others? Look at the countries, cities, languages, professions and kinds of accounts (activists, media, NGOs, politicians, artists, religious accounts, ordinary users who like the posts of one flotilla account, …).
Write one short line about it, then a last line "Name: " followed by a name of 2 to 4 words in English. When most members share a country, region or language, start the name with it (e.g. "Italian Labour Activists"). The name must differ from the names already given. Do not use usernames, and do not use "Global Sumud", "Flotilla" or "Palestine" in the name unless nothing else sets the community apart."""
# {taken}: the names given to the larger communities of the run so far (empty for the first one), at most
# the last max_taken of them: with hundreds of communities the full list would not fit the context. A name
# that repeats one of the earlier names anyway gets the community id appended.
max_taken = 50
taken = """Names already given to other communities: {names}
"""

[communities.weights]              # how much each feature block counts
follows_out = 1.0                  # accounts the user follows
follows_in = 1.0                   # accounts that follow the user
engaged_media = 1.0                # posts the user liked / commented on / reposted
engaged_owner = 0.5                # owners of those posts (denser than single posts)
mentions = 0.5                     # users the user @mentions

[activation]
primary = ["likes", "comments", "reposts"]   # which interactions count as primary exposure
include_mentioned = false          # users @mentioned in comments under the post count as primary
owner_audience = true              # report the followers of the post authors as level 0

# 'har-analyzer export --format viewer': the precomputed bundle for the netview web application.
[viewer]
influencer_min = 10000             # follower_count above this = influencer (pink, labelled, never absorbed)
anonymize_below = 10000            # accounts with fewer followers lose id, username, name and bio (--no-anonymize)
min_community_size = 5             # communities with fewer visible members are dissolved (unclustered)
source_community = true            # unclustered whitelist accounts form their own "Source accounts" community
sentiment_prompt = ""              # prompt_hash of the sentiment ratings to use; "" = most recently used
sentiment_min_n = 5                # community pairs with fewer rated comments get no sentiment arrow
seed = 42
size_base = 1.0                    # node radius = size_base * (1 + size_k * sqrt(absorbed))
size_k = 0.35
node_margin = 0.4                  # minimum gap between two nodes after overlap removal
overlap_alpha = 0.6                # community overlap = alpha * cross links + (1 - alpha) * shared neighbours
sentiment_push = 1.0               # hostile community pairs are placed up to (1 + push) times further apart
sentiment_pull = 0.4               # supportive pairs up to (1 - pull) times closer
sentiment_axis = 0.25              # pull along x by the mean sentiment towards the GSF (0 = off)
community_iterations = 300         # ForceAtlas2 iterations inside each community
global_iterations = 120            # ForceAtlas2 iterations over all nodes (community gravity on)
community_gravity = 4.0            # pull of members outside their community sphere back into it
cloud_splats = 300                 # max. splats per community cloud
thumbnail_px = 160

[viewer.edge_weights]              # layout weight per link type (repeats count as 1 + ln n)
follow = 1.0
like = 1.0
repost = 1.0
comment = 2.0
reply = 2.0
mention = 1.5
tag = 1.0
coauthor = 3.0
'''

DEFAULTS = tomllib.loads(DEFAULT_TOML)
FILENAME = "analysis.toml"


def _merge(base: dict, override: dict) -> dict:
    out = copy.deepcopy(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = _merge(out[key], value)
        else:
            out[key] = value
    return out


def load(root: Path) -> dict:
    path = root / FILENAME
    if not path.exists():
        return copy.deepcopy(DEFAULTS)
    with path.open("rb") as fh:
        user = tomllib.load(fh)
    if "sentiment" in user.get("comments", {}).get("prompts", {}):
        raise SystemExit(f"{path}: [comments.prompts.sentiment] is no longer used – the sentiment is rated in "
                         f"steps, configured in [comments.sentiment] (see 'analyze comments --write-config')")
    cfg = _merge(DEFAULTS, user)
    # A prompt table replaces the default one: otherwise default 'labels' would stick to a new template.
    for dim, spec in user.get("comments", {}).get("prompts", {}).items():
        cfg["comments"]["prompts"][dim] = copy.deepcopy(spec)
    return cfg


def write_default(root: Path) -> Path:
    path = root / FILENAME
    if path.exists():
        raise SystemExit(f"{path} already exists – edit it, or delete it to get the defaults again")
    path.write_text(DEFAULT_TOML, encoding="utf-8")
    return path
