"""Communities of an ``analyze communities`` run, mapped onto the visible nodes.

- Absorbed leaves inherit the community of their host.
- Communities with fewer than ``min_community_size`` visible members are dissolved (unclustered).
- With ``source_community`` the unclustered whitelist accounts form one extra community,
  "Source accounts". Most GSF accounts share too few features to be clustered, and without them
  nearly every comment would point at "no community".
- Ids are renumbered 0 … C-1, largest first; ``UNCLUSTERED`` marks the rest.
- ``name``: the name the LLM gave the community (``analyze name-communities``), if any.
"""

import colorsys
import json
import logging
from dataclasses import dataclass

from ..analysis import community_names

log = logging.getLogger(__name__)

UNCLUSTERED = 0xFFFF
GOLDEN = 0.618033988749895


@dataclass
class Community:
    id: int
    source_id: int | None            # community_id in 04_analysis (None = source community)
    members: list[int]               # node indices
    label: str
    top_users: list[str]
    top_features: list[str]
    is_source: bool = False
    colour: str = ""
    name: str | None = None


def latest_run(conn) -> int | None:
    row = conn.execute("SELECT MAX(run_id) FROM analysis_runs WHERE kind = 'communities' "
                       "AND finished_at IS NOT NULL AND run_id IN (SELECT run_id FROM community_membership)").fetchone()
    return row[0]


def palette(n: int) -> list[str]:
    """Well separated colours that avoid red, pink and white (reserved for the nodes).

    Hues run from orange (25°) to violet (285°) in golden-ratio steps.
    """
    out = []
    for i in range(n):
        hue = (25 + ((i * GOLDEN) % 1.0) * 260) / 360
        light = 0.58 if i % 2 == 0 else 0.48
        r, g, b = colorsys.hls_to_rgb(hue, light, 0.68)
        out.append(f"#{round(r * 255):02x}{round(g * 255):02x}{round(b * 255):02x}")
    return out


def assign(conn, run_id: int, visible_users: list[str], whitelist_nodes: set[int], cfg: dict
           ) -> tuple[list[int], list[Community]]:
    """Community per node (``UNCLUSTERED`` if none) and the communities, largest first."""
    membership = dict(conn.execute("SELECT user_id, community_id FROM community_membership "
                                   "WHERE run_id = ? AND community_id IS NOT NULL", (run_id,)).fetchall())
    summaries = {r[0]: (json.loads(r[1] or "[]"), json.loads(r[2] or "[]")) for r in conn.execute(
        "SELECT community_id, top_users, top_features FROM community_summary WHERE run_id = ?", (run_id,))}
    names = community_names.names(conn, run_id)
    groups: dict[int, list[int]] = {}
    for node, user_id in enumerate(visible_users):
        cid = membership.get(user_id)
        if cid is not None:
            groups.setdefault(cid, []).append(node)
    min_size = cfg["min_community_size"]
    kept = sorted((g for g in groups.items() if len(g[1]) >= min_size), key=lambda g: (-len(g[1]), g[0]))
    communities = []
    for cid, members in kept:
        top_users, top_features = summaries.get(cid, ([], []))
        communities.append(Community(len(communities), cid, members, ", ".join(top_users[:3]) or f"#{cid}",
                                     top_users, top_features, name=names.get(cid)))
    of = [UNCLUSTERED] * len(visible_users)
    for c in communities:
        for node in c.members:
            of[node] = c.id
    if cfg["source_community"]:
        sources = sorted(n for n in whitelist_nodes if of[n] == UNCLUSTERED)
        if sources:
            c = Community(len(communities), None, sources, "Source accounts", [], [], is_source=True)
            communities.append(c)
            for node in sources:
                of[node] = c.id
    for c, colour in zip(communities, palette(len(communities))):
        c.colour = colour
    log.info("%d communities (run #%d, %d named by the LLM) with %d of %d visible nodes", len(communities), run_id,
             sum(c.name is not None for c in communities), sum(len(c.members) for c in communities),
             len(visible_users))
    return of, communities
