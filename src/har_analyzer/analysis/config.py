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
skip_without_letters = true        # emoji-only / @mention-only comments are not sent (stored as skipped)
batch_size = 50                    # commit results every N ratings

# Placeholders: {subject} {poster} {poster_name} {caption} {comment} {parent_comment}
# Put the parts shared by many comments (caption) first: llama.cpp caches the common prefix.
# A prompt with 'labels' is scored by the probabilities of those answer words (first token, matched
# by prefix), score = sum(p * value) / sum(p); without 'labels' the answer is a number (see scoring).
# A prompt table in analysis.toml replaces the default table completely (template and labels).
#
# Sentiment: tuned for BLOOMZ on 454 hand-labelled comments (ANALYSIS_PLAN.md 5.7). Without the
# caption and with positive/negative answer words it ranks far better than the -5 … 5 question.
[comments.prompts.sentiment]
template = """Comment on a post by the Global Sumud Flotilla: "{comment}"
What is the attitude of this comment towards the flotilla: positive or negative?"""
labels = { positive = 5, negative = -5 }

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
min_features = 3
max_df = 0.05                      # drop features shared by more than 5 % of the users (hubs)
method = "louvain"                 # components | louvain
min_size = 3                       # smaller groups are reported as unclustered
seed = 42                          # Louvain is randomised; fixed for reproducible runs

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
