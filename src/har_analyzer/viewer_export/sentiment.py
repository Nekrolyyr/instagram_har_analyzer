"""Comment sentiment per node, per community and between communities.

The ratings measure the attitude of a comment towards the GSF, not towards the person it answers.
``S[A][B]`` therefore uses:

- comments by members of A on posts authored by members of B (sentiment towards the GSF post), and
- replies by A to comments by members of B – scored with the ``stance_parent`` prompt (agreement
  with the parent comment) when such ratings exist, else with the sentiment score.

Pairs with fewer than ``sentiment_min_n`` comments are left out.
"""

import logging
import math
from dataclasses import dataclass

from .communities import UNCLUSTERED

log = logging.getLogger(__name__)


@dataclass
class Stat:
    n: int = 0
    total: float = 0.0
    squares: float = 0.0

    def add(self, x: float) -> None:
        self.n += 1
        self.total += x
        self.squares += x * x

    @property
    def mean(self) -> float | None:
        return self.total / self.n if self.n else None

    @property
    def std(self) -> float | None:
        if not self.n:
            return None
        return math.sqrt(max(0.0, self.squares / self.n - (self.total / self.n) ** 2))


def current_prompt(conn, dimension: str, configured: str = "") -> str | None:
    if configured:
        return configured
    row = conn.execute("SELECT prompt_hash FROM prompts WHERE dimension = ? "
                       "AND prompt_hash IN (SELECT prompt_hash FROM comment_ratings WHERE status = 'ok') "
                       "ORDER BY last_used_at DESC LIMIT 1", (dimension,)).fetchone()
    return row[0] if row else None


def scores(conn, dimension: str, prompt_hash: str | None) -> dict[str, float]:
    if not prompt_hash:
        return {}
    return dict(conn.execute("SELECT comment_pk, score FROM comment_ratings WHERE dimension = ? AND prompt_hash = ? "
                             "AND status = 'ok' AND score IS NOT NULL", (dimension, prompt_hash)).fetchall())


@dataclass
class SentimentResult:
    prompt_hash: str | None
    stance_prompt_hash: str | None
    comment_scores: dict[str, float]            # comment_pk -> sentiment
    relevance: dict[str, float]
    node: dict[int, Stat]                       # node -> sentiment of the user's (and absorbed users') comments
    community: dict[int, Stat]
    matrix: dict[tuple[int, int], Stat]         # (src community, dst community)


def compute(conn, node_of: dict[str, int], community_of: list[int], cfg: dict) -> SentimentResult:
    prompt = current_prompt(conn, "sentiment", cfg["sentiment_prompt"])
    stance_prompt = current_prompt(conn, "stance_parent")
    sentiment = scores(conn, "sentiment", prompt)
    stance = scores(conn, "stance_parent", stance_prompt)
    relevance = scores(conn, "relevance", current_prompt(conn, "relevance"))
    authors: dict[str, set[str]] = {}
    for media_pk, user_id in conn.execute("SELECT media_pk, user_id FROM ds.media_authors "
                                          "UNION SELECT media_pk, owner_id FROM ds.media WHERE owner_id IS NOT NULL"):
        authors.setdefault(media_pk, set()).add(user_id)
    comment_author = dict(conn.execute("SELECT comment_pk, user_id FROM ds.comments"))

    def community(user_id) -> int | None:
        node = node_of.get(user_id)
        if node is None or community_of[node] == UNCLUSTERED:
            return None
        return community_of[node]

    nodes: dict[int, Stat] = {}
    communities: dict[int, Stat] = {}
    matrix: dict[tuple[int, int], Stat] = {}
    for comment_pk, media_pk, user_id, parent in conn.execute(
            "SELECT comment_pk, media_pk, user_id, parent_comment_pk FROM ds.comments"):
        score = sentiment.get(comment_pk)
        node = node_of.get(user_id)
        if score is not None and node is not None:
            nodes.setdefault(node, Stat()).add(score)
        src = community(user_id)
        if src is None:
            continue
        if score is not None:
            communities.setdefault(src, Stat()).add(score)
        if parent:
            targets = {community(comment_author.get(parent))}
            score = stance.get(comment_pk, score)
        else:
            targets = {community(a) for a in authors.get(media_pk, ())}
        if score is None:
            continue
        for dst in targets - {None, src}:
            matrix.setdefault((src, dst), Stat()).add(score)
    min_n = cfg["sentiment_min_n"]
    matrix = {k: v for k, v in matrix.items() if v.n >= min_n}
    log.info("Sentiment: %d rated comments (prompt %s), %d community pairs with >= %d comments%s",
             len(sentiment), prompt, len(matrix), min_n,
             f", stance prompt {stance_prompt}" if stance_prompt else "")
    return SentimentResult(prompt, stance_prompt, sentiment, relevance, nodes, communities, matrix)
