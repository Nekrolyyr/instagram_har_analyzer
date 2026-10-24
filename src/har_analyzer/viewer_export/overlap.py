"""Overlap between communities: direct links between their members and shared neighbours.

``cross(A,B)``   = summed link weight between members of A and B / sqrt(vol(A) · vol(B))
``jaccard(A,B)`` = Jaccard index of the sets of users linked to A and to B (over the full graph,
                   so accounts that both communities follow count even if they are absorbed)
``overlap``      = alpha · min(1, cross) + (1 - alpha) · jaccard
"""

import math
from dataclasses import dataclass

from .communities import UNCLUSTERED


@dataclass
class Overlap:
    overlap: float
    cross: float
    jaccard: float


def compute(graph, weights: dict, community_of_user: dict[int, int], n_communities: int, alpha: float
            ) -> dict[tuple[int, int], Overlap]:
    """``community_of_user``: graph index -> community (absorbed users through their host)."""
    volume = [0.0] * n_communities
    cross: dict[tuple[int, int], float] = {}
    reach: list[set[int]] = [set() for _ in range(n_communities)]
    for (a, b), link in graph.links.items():
        w = link.weight(weights)
        ca = community_of_user.get(a, UNCLUSTERED)
        cb = community_of_user.get(b, UNCLUSTERED)
        if ca != UNCLUSTERED:
            volume[ca] += w
            reach[ca].add(b)
        if cb != UNCLUSTERED:
            volume[cb] += w
            reach[cb].add(a)
        if ca != UNCLUSTERED and cb != UNCLUSTERED and ca != cb:
            key = (min(ca, cb), max(ca, cb))
            cross[key] = cross.get(key, 0.0) + w
    out = {}
    for a in range(n_communities):
        for b in range(a + 1, n_communities):
            c = cross.get((a, b), 0.0)
            c = c / math.sqrt(volume[a] * volume[b]) if c else 0.0
            union = len(reach[a] | reach[b])
            j = len(reach[a] & reach[b]) / union if union else 0.0
            value = alpha * min(1.0, c) + (1 - alpha) * j
            if value > 0:
                out[(a, b)] = Overlap(value, c, j)
    return out
