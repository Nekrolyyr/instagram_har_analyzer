"""Overlap removal: push apart every pair of node spheres closer than r_i + r_j + margin.

Each round finds the candidate pairs with a KD-tree and moves both nodes along their connecting
line until they just touch, the lighter one further (by mass share). Repeats until no pair overlaps
(or ``max_rounds``).
"""

import logging

import numpy as np

log = logging.getLogger(__name__)


def overlapping_pairs(pos: np.ndarray, radius: np.ndarray, margin: float) -> np.ndarray:
    from scipy.spatial import cKDTree

    tree = cKDTree(pos)
    pairs = tree.query_pairs(2 * float(radius.max()) + margin, output_type="ndarray")
    if len(pairs) == 0:
        return pairs
    i, j = pairs[:, 0], pairs[:, 1]
    d = np.linalg.norm(pos[i] - pos[j], axis=1)
    return pairs[d < radius[i] + radius[j] + margin - 1e-9]


def spread_factor(pos: np.ndarray, radius: np.ndarray, margin: float, quantile: float = 0.9) -> float:
    """Uniform scale for which ``quantile`` of the nodes are clear of their nearest neighbour.

    ForceAtlas2 distances do not know the node sizes; scaling first leaves only local fixes to
    ``remove`` instead of jams that would have to push whole dense regions apart.
    """
    from scipy.spatial import cKDTree

    if len(pos) < 2:
        return 1.0
    d, j = cKDTree(pos).query(pos, k=2)
    need = radius + radius[j[:, 1]] + margin
    ratio = need / np.maximum(d[:, 1], 1e-9)
    return float(max(1.0, np.quantile(ratio, quantile)))


def remove(pos: np.ndarray, radius: np.ndarray, margin: float, mass: np.ndarray | None = None,
           max_rounds: int = 200, seed: int = 0) -> tuple[np.ndarray, int]:
    """Return (positions, overlapping pairs left)."""
    pos = np.array(pos, dtype=np.float64)
    if len(pos) < 2:
        return pos, 0
    mass = np.ones(len(pos)) if mass is None else np.asarray(mass, dtype=np.float64)
    rng = np.random.default_rng(seed)
    pairs = overlapping_pairs(pos, radius, margin)
    rounds = 0
    while len(pairs) and rounds < max_rounds:
        rounds += 1
        i, j = pairs[:, 0], pairs[:, 1]
        delta = pos[j] - pos[i]
        d = np.linalg.norm(delta, axis=1)
        same = d < 1e-9
        if same.any():                                   # identical positions: random direction
            delta[same] = rng.normal(size=(same.sum(), 3))
            d[same] = np.linalg.norm(delta[same], axis=1)
        need = radius[i] + radius[j] + margin - d + 1e-6
        unit = delta / d[:, None]
        share_i = mass[j] / (mass[i] + mass[j])
        move = np.zeros_like(pos)
        np.add.at(move, i, -unit * (need * share_i)[:, None])
        np.add.at(move, j, unit * (need * (1 - share_i))[:, None])
        # Corrections of all pairs of a node add up: averaging them instead never resolves dense jams.
        pos += move
        pairs = overlapping_pairs(pos, radius, margin)
    if len(pairs):
        log.warning("%d overlapping node pairs left after %d rounds", len(pairs), rounds)
    return pos, len(pairs)
