"""The user graph: media are not nodes, every interaction becomes a link between two users.

Links are undirected for layout and absorption. Per user pair the graph keeps the link types
(bitmask), the direction(s), a weight and two times:

- ``t_exact``: earliest exact action time on the link (comment, reply, mention, tag, co-author)
- ``t_lb``:    earliest *possible* time of the link – ``t_exact`` or, for likes and reposts, the publish
               time of the liked post (the like happened after it). Follows have no time.
"""

import math
from dataclasses import dataclass, field

FOLLOW, LIKE, COMMENT, REPLY, MENTION, TAG, COAUTHOR, REPOST = (1 << i for i in range(8))
TYPE_BITS = {"follow": FOLLOW, "like": LIKE, "comment": COMMENT, "reply": REPLY, "mention": MENTION,
             "tag": TAG, "coauthor": COAUTHOR, "repost": REPOST}
# Directions of a pair (a < b): a → b, b → a.
FORWARD, BACKWARD = 1, 2

# Interactions with a post link to its owner only. Co-authored posts are common (GSF delegations post
# together); linking a like to every co-author would make one like a link to several accounts and keep
# most likers from being absorbed. Co-authors are tied to the owner by their own 'coauthor' link.
# (type, sql returning src, dst, exact time, lower-bound time)
LINK_SQL = {
    "follow": "SELECT follower_id, followee_id, NULL, NULL FROM ds.follows",
    "like": """SELECT l.user_id, m.owner_id, NULL, m.taken_at FROM ds.likes l JOIN ds.media m USING (media_pk)""",
    "repost": """SELECT r.user_id, m.owner_id, NULL, m.taken_at FROM ds.reposts r JOIN ds.media m USING (media_pk)""",
    "comment": """SELECT c.user_id, m.owner_id, c.created_at, c.created_at FROM ds.comments c
                  JOIN ds.media m USING (media_pk) WHERE c.parent_comment_pk IS NULL""",
    "reply": """SELECT c.user_id, p.user_id, c.created_at, c.created_at FROM ds.comments c
                JOIN ds.comments p ON p.comment_pk = c.parent_comment_pk""",
    "mention": """SELECT author_id, mentioned_user_id, created_at, created_at FROM ds.mentions""",
    "tag": """SELECT m.owner_id, t.user_id, m.taken_at, m.taken_at FROM ds.media_tags t
              JOIN ds.media m USING (media_pk)""",
    "coauthor": """SELECT m.owner_id, a.user_id, m.taken_at, m.taken_at FROM ds.media_authors a
                   JOIN ds.media m USING (media_pk) WHERE a.role = 'coauthor'""",
}


@dataclass
class Link:
    types: int = 0
    direction: int = 0
    counts: dict = field(default_factory=dict)      # type name -> occurrences
    t_exact: float | None = None
    t_lb: float | None = None

    def weight(self, weights: dict) -> float:
        """Sum over the types of type weight × (1 + ln count): repeated likes count, but sub-linearly."""
        return sum(weights.get(t, 1.0) * (1 + math.log(c)) for t, c in self.counts.items())


@dataclass
class UserGraph:
    ids: list[str]                                  # index -> user_id
    index: dict[str, int]
    links: dict[tuple[int, int], Link]              # (a, b) with a < b
    neighbours: list[set[int]]

    @property
    def n(self) -> int:
        return len(self.ids)


def _min(a, b):
    return b if a is None else a if b is None else min(a, b)


def build(conn) -> UserGraph:
    """All users with at least one link to another user (self-links are dropped)."""
    ids: list[str] = []
    index: dict[str, int] = {}
    links: dict[tuple[int, int], Link] = {}

    def idx(user_id: str) -> int:
        i = index.get(user_id)
        if i is None:
            i = index[user_id] = len(ids)
            ids.append(user_id)
        return i

    for kind, sql in LINK_SQL.items():
        for src, dst, t_exact, t_lb in conn.execute(sql):
            if not src or not dst or src == dst:
                continue
            a, b = idx(src), idx(dst)
            key, direction = ((a, b), FORWARD) if a < b else ((b, a), BACKWARD)
            link = links.get(key)
            if link is None:
                link = links[key] = Link()
            link.types |= TYPE_BITS[kind]
            link.direction |= direction
            link.counts[kind] = link.counts.get(kind, 0) + 1
            link.t_exact = _min(link.t_exact, t_exact)
            link.t_lb = _min(link.t_lb, t_lb)
    neighbours: list[set[int]] = [set() for _ in ids]
    for a, b in links:
        neighbours[a].add(b)
        neighbours[b].add(a)
    return UserGraph(ids, index, links, neighbours)


def link(graph: UserGraph, a: int, b: int) -> Link:
    return graph.links[(a, b) if a < b else (b, a)]
