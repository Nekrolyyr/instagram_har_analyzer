"""Leaf absorption: a user with exactly one neighbour is merged into that neighbour (the host).

One pass over the original leaves only – repeating it would collapse whole chains and trees.
Protected users (whitelist accounts, influencers) are never absorbed and stay visible even without
any link. Of an isolated pair the user with more followers stays (ties: the lower index).
"""

from dataclasses import dataclass

from ..restructure import whitelist
from . import graph as user_graph
from .graph import UserGraph


@dataclass
class Absorption:
    visible: list[int]               # graph indices of the visible nodes, in node order
    node_of: dict[int, int]          # graph index -> node index (visible nodes and absorbed leaves)
    host: dict[int, int]             # absorbed graph index -> host graph index
    absorbed: dict[int, list[int]]   # host graph index -> absorbed graph indices

    def is_absorbed(self, g: int) -> bool:
        return g in self.host


def whitelist_ids(conn, whitelist_path) -> set[str]:
    """User ids of the whitelist accounts (also under earlier usernames)."""
    ids = set()
    for name in whitelist.load(whitelist_path) or []:
        ids |= {r[0] for r in conn.execute(
            "SELECT user_id FROM ds.users WHERE lower(username) = ? "
            "UNION SELECT user_id FROM ds.username_history WHERE lower(username) = ?", (name, name))}
    return ids


def protected_ids(conn, whitelist_path, influencer_min: int) -> set[str]:
    """Never absorbed: whitelist accounts and influencers (more than ``influencer_min`` followers)."""
    influencers = {r[0] for r in conn.execute("SELECT user_id FROM ds.users WHERE follower_count > ?",
                                              (influencer_min,))}
    return whitelist_ids(conn, whitelist_path) | influencers


def leaf_hosts(conn, whitelist_path, influencer_min: int) -> dict[str, str]:
    """leaf user_id -> host user_id, exactly as the viewer export absorbs them (used by ``analyze communities``)."""
    g = user_graph.build(conn)
    protected = {g.index[u] for u in protected_ids(conn, whitelist_path, influencer_min) if u in g.index}
    followers = {g.index[u]: n or 0 for u, n in conn.execute("SELECT user_id, follower_count FROM ds.users")
                 if u in g.index}
    return {g.ids[leaf]: g.ids[host] for leaf, host in absorb(g, protected, followers).host.items()}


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
