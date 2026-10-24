"""The full layout: community spheres → ForceAtlas2 per community → unclustered nodes → global
refinement with the community sphere force → overlap removal.

1. ``macro.place`` gives every community a centre and a radius (rules 3 and 4).
2. Each community is laid out alone with ForceAtlas2 on its internal links (rule 1), centred and
   scaled into its sphere.
3. Unclustered nodes start at the mean of their placed neighbours and are laid out by ForceAtlas2
   alone while the communities stay fixed.
4. A short global ForceAtlas2 pass over all nodes lets bridging members drift towards the
   communities they link to; the sphere force keeps members inside their own sphere.
5. The layout is scaled up until most nodes have room, then ``no_overlap.remove`` separates the
   remaining overlapping nodes (rule 2).

With ``previous`` (user index -> position of an earlier bundle) known nodes start where they were,
so the picture stays stable when the data grows.
"""

import logging
import math
import time

import numpy as np

from . import fa3d, macro, no_overlap

log = logging.getLogger(__name__)


def _adjacency(n: int, src: np.ndarray, dst: np.ndarray) -> list[list[int]]:
    adj: list[list[int]] = [[] for _ in range(n)]
    for a, b in zip(src.tolist(), dst.tolist()):
        adj[a].append(b)
        adj[b].append(a)
    return adj


def layout(src: np.ndarray, dst: np.ndarray, w: np.ndarray, radius: np.ndarray, community_of: np.ndarray,
           members: list[np.ndarray], overlap: dict, sentiment_sym: dict, mean_sentiment: list[float | None],
           cfg: dict, previous: dict[int, np.ndarray] | None = None) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Return (node positions (N, 3), community centres (C, 3), community radii (C,))."""
    started = time.monotonic()
    n = len(radius)
    seed = cfg["seed"]
    rng = np.random.default_rng(seed)
    margin = cfg["node_margin"]
    mass = np.ones(n)
    np.add.at(mass, src, 1)
    np.add.at(mass, dst, 1)

    sphere_r = macro.radii([radius[m] for m in members], margin)
    centres = macro.place(sphere_r, overlap, sentiment_sym, mean_sentiment, push=cfg["sentiment_push"],
                          pull=cfg["sentiment_pull"], axis=cfg["sentiment_axis"], seed=seed)
    log.info("Layout: %d community spheres placed (%.1fs)", len(members), time.monotonic() - started)

    pos = np.zeros((n, 3))
    placed = np.zeros(n, dtype=bool)
    internal = community_of[src] == community_of[dst]
    for cid, m in enumerate(members):
        if not len(m):
            continue
        local = np.full(n, -1)
        local[m] = np.arange(len(m))
        e = internal & (community_of[src] == cid)
        ls, ld = local[src[e]], local[dst[e]]
        p = fa3d.forceatlas2(rng.normal(size=(len(m), 3)), ls, ld, w[e], cfg["community_iterations"],
                             mass=mass[m])
        p -= p.mean(0)
        spread = float(np.percentile(np.linalg.norm(p, axis=1), 85)) if len(m) > 1 else 0.0
        scale = 0.85 * sphere_r[cid] / spread if spread > 0 else 0.0
        pos[m] = centres[cid] + p * scale
        placed[m] = True
    log.info("Layout: communities laid out (%.1fs)", time.monotonic() - started)

    adj = _adjacency(n, src, dst)
    extent = float(np.linalg.norm(centres, axis=1).max() + sphere_r.max()) if len(members) else 10.0 * math.sqrt(n)
    if previous:
        for i, p in previous.items():
            pos[i] = p
            placed[i] = True
    for i in np.flatnonzero(~placed):
        nbrs = [j for j in adj[i] if placed[j]]
        if nbrs:
            pos[i] = pos[nbrs].mean(0) + rng.normal(size=3) * radius[i] * 3
        else:
            direction = rng.normal(size=3)
            pos[i] = direction / np.linalg.norm(direction) * extent * rng.uniform(0.8, 1.2)
    unclustered = ~np.isin(np.arange(n), np.concatenate(members) if members else np.zeros(0, int))

    kr = fa3d.calibrate_kr(pos, src, dst, w, mass)
    kg = 0.5 * kr * mass.sum() / max(extent, 1.0) ** 2
    step = 0.02 * extent
    iterations = cfg["global_iterations"]
    pos = fa3d.forceatlas2(pos, src, dst, w, iterations, mass=mass, kr=kr, kg=kg,
                           fixed=~unclustered if previous is None else None, max_step=step)
    log.info("Layout: unclustered nodes placed (%.1fs)", time.monotonic() - started)

    node_centre = np.zeros((n, 3))
    node_radius = np.full(n, np.inf)
    for cid, m in enumerate(members):
        node_centre[m] = centres[cid]
        node_radius[m] = sphere_r[cid]
    pos = fa3d.forceatlas2(pos, src, dst, w, max(1, iterations // 2), mass=mass, kr=kr, kg=kg,
                           sphere_centre=node_centre, sphere_radius=node_radius,
                           sphere_gravity=cfg["community_gravity"] * kr * mass.sum() / max(extent, 1.0) ** 2,
                           max_step=step / 2)
    log.info("Layout: global refinement done (%.1fs)", time.monotonic() - started)

    scale = no_overlap.spread_factor(pos, radius, margin)
    if scale > 1:
        centre = pos.mean(0)
        pos = centre + (pos - centre) * scale
        centres = centre + (centres - centre) * scale
        sphere_r = sphere_r * scale
        log.info("Layout: scaled by %.2f so that nodes have room", scale)
    pos, left = no_overlap.remove(pos, radius, margin, mass, seed=seed)
    log.info("Layout: overlap removal done, %d pairs left (%.1fs)", left, time.monotonic() - started)
    return pos, centres, sphere_r
