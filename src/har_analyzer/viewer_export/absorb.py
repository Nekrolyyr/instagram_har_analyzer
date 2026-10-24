"""Leaf absorption: a user with exactly one neighbour is merged into that neighbour (the host).

One pass over the original leaves only – repeating it would collapse whole chains and trees.
Protected users (whitelist accounts, influencers) are never absorbed and stay visible even without
any link. Of an isolated pair the user with more followers stays (ties: the lower index).
"""

from dataclasses import dataclass

from .graph import UserGraph


@dataclass
class Absorption:
    visible: list[int]               # graph indices of the visible nodes, in node order
    node_of: dict[int, int]          # graph index -> node index (visible nodes and absorbed leaves)
    host: dict[int, int]             # absorbed graph index -> host graph index
    absorbed: dict[int, list[int]]   # host graph index -> absorbed graph indices

    def is_absorbed(self, g: int) -> bool:
        return g in self.host


def absorb(graph: UserGraph, protected: set[int], followers: dict[int, int],
           extra_nodes: list[int] = ()) -> Absorption:
    """``extra_nodes``: protected users without links, added as visible nodes (indices >= graph.n)."""
    host: dict[int, int] = {}
    for g, nbrs in enumerate(graph.neighbours):
        if len(nbrs) != 1 or g in protected:
            continue
        (h,) = nbrs
        if len(graph.neighbours[h]) == 1 and h not in protected:
            # isolated pair: absorb only the weaker of the two
            if (followers.get(g, 0), -g) > (followers.get(h, 0), -h):
                continue
        host[g] = h
    absorbed: dict[int, list[int]] = {}
    for g, h in host.items():
        absorbed.setdefault(h, []).append(g)
    visible = [g for g in range(graph.n) if g not in host] + list(extra_nodes)
    node_of = {g: i for i, g in enumerate(visible)}
    for g, h in host.items():
        node_of[g] = node_of[h]
    return Absorption(visible, node_of, host, absorbed)
