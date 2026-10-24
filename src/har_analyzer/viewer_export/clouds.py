"""Community clouds: splats (x, y, z, radius) sampled from the member positions, and an ellipsoid.

The viewer draws every splat as a soft Gaussian sprite with additive blending, which gives the hazy
cloud; overlapping communities mix their colours. Large nodes are sampled more often, and a splat's
radius follows the local density (distance to the k-th nearest member) so sparse regions stay covered.
"""

from dataclasses import dataclass

import numpy as np


@dataclass
class Cloud:
    centre: np.ndarray        # (3,)
    radius: float             # 80th percentile distance of the members from the centre (+ node radius)
    covariance: np.ndarray    # (3, 3)
    splats: np.ndarray        # (k, 4) float32


def core(pos: np.ndarray, sphere_centre: np.ndarray, sphere_radius: float, reach: float = 1.3) -> np.ndarray:
    """Members inside (1.3 ×) their community sphere – or all of them if that is less than half.

    Bridging members drift towards the communities they link to; drawn into the cloud they would
    stretch it across the whole network.
    """
    inside = np.linalg.norm(pos - sphere_centre, axis=1) <= reach * sphere_radius
    return inside if inside.sum() >= max(3, len(pos) / 2) else np.ones(len(pos), dtype=bool)


def build(pos: np.ndarray, radius: np.ndarray, max_splats: int, seed: int) -> Cloud:
    from scipy.spatial import cKDTree

    n = len(pos)
    centre = pos.mean(0)
    dist = np.linalg.norm(pos - centre, axis=1) + radius
    extent = float(np.percentile(dist, 80)) if n else 1.0
    covariance = np.cov(pos.T) if n > 1 else np.eye(3) * radius.max() ** 2
    rng = np.random.default_rng(seed)
    p = radius ** 2 / (radius ** 2).sum()
    pick = np.sort(rng.choice(n, size=min(n, max_splats), replace=False, p=p)) if n else np.zeros(0, int)
    if n > 1:
        k = min(6, n - 1)
        knn, _ = cKDTree(pos).query(pos[pick], k=k + 1)
        local = knn[:, -1]
    else:
        local = np.zeros(len(pick))
    splat_r = np.maximum.reduce([1.6 * local, 2.5 * radius[pick], np.full(len(pick), 0.12 * extent)])
    splats = np.column_stack([pos[pick], splat_r]).astype(np.float32)
    return Cloud(centre, extent, covariance, splats)
