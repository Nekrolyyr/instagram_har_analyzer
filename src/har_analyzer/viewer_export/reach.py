"""Reach of every medium, by the same rule as the time seeker.

- direct (level 1): likers, reposters, commenters and users @mentioned in comments under the post.
  Time: the comment time, else the publish time of the post (a like follows the post).
- one hop (level 2): neighbours of direct users in the user graph, at ``max(t_direct, t_lb(link))``.
  The post's authors are neither reached nor pass reach on – otherwise the main account would reach
  the whole graph in one step (same as ``analyze activation``).

Reached absorbed leaves are counted for their host; only visible nodes get a reach time.
"""

import math
from dataclasses import dataclass, field

import numpy as np

from .absorb import Absorption
from .graph import UserGraph

DIRECT_SQL = {
    "likes": "SELECT l.media_pk, l.user_id, m.taken_at FROM ds.likes l JOIN ds.media m USING (media_pk)",
    "reposts": "SELECT r.media_pk, r.user_id, m.taken_at FROM ds.reposts r JOIN ds.media m USING (media_pk)",
    "comments": "SELECT media_pk, user_id, created_at FROM ds.comments",
    "mentioned": "SELECT media_pk, mentioned_user_id, created_at FROM ds.mentions "
                 "WHERE source_type = 'comment' AND mentioned_user_id IS NOT NULL",
}


@dataclass
class MediaReach:
    direct: dict[int, float] = field(default_factory=dict)    # node -> time
    hop: dict[int, float] = field(default_factory=dict)
    absorbed_reached: int = 0

    def arrays(self, t0: int) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
        def pack(d):
            idx = np.array(sorted(d), dtype="<u4")
            t = np.array([d[i] - t0 if math.isfinite(d[i]) else 0.0 for i in idx], dtype="<f4")
            return idx, t
        return (*pack(self.direct), *pack(self.hop))


def compute(conn, graph: UserGraph, absorption: Absorption, authors: dict[str, set[str]]
            ) -> dict[str, MediaReach]:
    direct_users: dict[str, dict[int, float]] = {}
    for sql in DIRECT_SQL.values():
        for media_pk, user_id, t in conn.execute(sql):
            g = graph.index.get(user_id)
            if g is None or user_id in authors.get(media_pk, ()):
                continue
            t = math.inf if t is None else float(t)
            users = direct_users.setdefault(media_pk, {})
            users[g] = min(users.get(g, math.inf), t)
    out: dict[str, MediaReach] = {}
    for media_pk, users in direct_users.items():
        excluded = {graph.index[a] for a in authors.get(media_pk, ()) if a in graph.index}
        hop: dict[int, float] = {}
        for g, t in users.items():
            for h in graph.neighbours[g]:
                if h in users or h in excluded:
                    continue
                key = (g, h) if g < h else (h, g)
                lb = graph.links[key].t_lb
                th = max(t, lb) if lb is not None else t
                if th < hop.get(h, math.inf):
                    hop[h] = th
        reach = MediaReach()
        for level, src in ((reach.direct, users), (reach.hop, hop)):
            for g, t in src.items():
                if absorption.is_absorbed(g):
                    reach.absorbed_reached += 1
                    continue
                node = absorption.node_of[g]
                if t < level.get(node, math.inf):
                    level[node] = t
        for node in reach.direct:
            reach.hop.pop(node, None)
        out[media_pk] = reach
    return out
