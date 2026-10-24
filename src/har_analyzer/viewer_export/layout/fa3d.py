"""ForceAtlas2 in three dimensions (Jacomy et al. 2014), with fixed nodes and a community sphere force.

Forces per node i (mass m = degree + 1):

- repulsion   kr · m_i · m_j / d          from every other node (exact; numba-parallel if installed)
- attraction  w_ij · d                    along every link
- gravity     kg · m_i                    towards the origin (unit strength, keeps parts together)
- sphere      cg · m_i · max(0, |p − c| − R)   towards the centre c of the node's community sphere
                                          when the node is outside it (members move freely inside)

Speed adapts per node and globally by swing and traction as in Gephi's implementation. Exact
repulsion is O(N²) per iteration – fine for the ~10–20k visible nodes of a bundle.
"""

import logging
import math

import numpy as np

log = logging.getLogger(__name__)

try:                                                    # optional: ~50x faster repulsion
    from numba import njit, prange

    @njit(parallel=True, fastmath=True, cache=True)
    def _repulsion_numba(pos, mass, kr, out):
        n = pos.shape[0]
        for i in prange(n):
            fx = 0.0
            fy = 0.0
            fz = 0.0
            xi, yi, zi, mi = pos[i, 0], pos[i, 1], pos[i, 2], mass[i]
            for j in range(n):
                if i == j:
                    continue
                dx = xi - pos[j, 0]
                dy = yi - pos[j, 1]
                dz = zi - pos[j, 2]
                d2 = dx * dx + dy * dy + dz * dz + 1e-6
                f = kr * mi * mass[j] / d2
                fx += dx * f
                fy += dy * f
                fz += dz * f
            out[i, 0] = fx
            out[i, 1] = fy
            out[i, 2] = fz

    HAVE_NUMBA = True
except ImportError:                                     # pragma: no cover - depends on the environment
    HAVE_NUMBA = False


def repulsion(pos: np.ndarray, mass: np.ndarray, kr: float) -> np.ndarray:
    out = np.zeros_like(pos)
    if HAVE_NUMBA:
        _repulsion_numba(pos, mass, kr, out)
        return out
    n = len(pos)
    chunk = max(1, 4_000_000 // max(n, 1))
    for start in range(0, n, chunk):
        d = pos[start:start + chunk, None, :] - pos[None, :, :]
        d2 = (d * d).sum(-1) + 1e-6
        f = kr * mass[start:start + chunk, None] * mass[None, :] / d2
        f[np.arange(len(f)), np.arange(start, start + len(f))] = 0.0
        out[start:start + chunk] = (d * f[..., None]).sum(1)
    return out


def calibrate_kr(pos: np.ndarray, src: np.ndarray, dst: np.ndarray, w: np.ndarray, mass: np.ndarray) -> float:
    """Repulsion constant for which the median link of the current layout is at equilibrium."""
    if len(src) == 0:
        return 1.0
    d2 = ((pos[src] - pos[dst]) ** 2).sum(1)
    ratio = w * d2 * np.sqrt(d2) / (mass[src] * mass[dst])
    value = float(np.median(ratio[d2 > 0])) if (d2 > 0).any() else 1.0
    return value if math.isfinite(value) and value > 0 else 1.0


def forceatlas2(pos: np.ndarray, src: np.ndarray, dst: np.ndarray, w: np.ndarray, iterations: int, *,
                mass: np.ndarray | None = None, kr: float = 1.0, kg: float = 1.0,
                fixed: np.ndarray | None = None, sphere_centre: np.ndarray | None = None,
                sphere_radius: np.ndarray | None = None, sphere_gravity: float = 0.0,
                jitter_tolerance: float = 1.0, max_speed: float = 10.0,
                max_step: float | None = None) -> np.ndarray:
    """Return new positions (float64, shape (N, 3)). ``fixed`` nodes feel forces but do not move;
    ``max_step`` caps the displacement per iteration (world units)."""
    pos = np.array(pos, dtype=np.float64)
    n = len(pos)
    if n == 0 or iterations <= 0:
        return pos
    if mass is None:
        mass = np.ones(n)
        np.add.at(mass, src, 1)
        np.add.at(mass, dst, 1)
    mass = np.asarray(mass, dtype=np.float64)
    w = np.asarray(w, dtype=np.float64)
    movable = np.ones(n, dtype=bool) if fixed is None else ~np.asarray(fixed, dtype=bool)
    old = np.zeros_like(pos)
    speed, efficiency = 1.0, 1.0
    for _ in range(iterations):
        force = repulsion(pos, mass, kr)
        if len(src):
            delta = pos[dst] - pos[src]
            pull = delta * w[:, None]
            np.add.at(force, src, pull)
            np.add.at(force, dst, -pull)
        dist = np.linalg.norm(pos, axis=1)
        force -= kg * mass[:, None] * pos / np.maximum(dist, 1e-9)[:, None]
        if sphere_centre is not None and sphere_gravity:
            off = pos - sphere_centre
            d = np.linalg.norm(off, axis=1)
            outside = np.maximum(0.0, d - sphere_radius)
            outside[~np.isfinite(sphere_radius)] = 0.0
            force -= (sphere_gravity * mass * outside / np.maximum(d, 1e-9))[:, None] * off

        swing = mass * np.linalg.norm(force - old, axis=1)
        traction = mass * np.linalg.norm(force + old, axis=1) / 2
        swing, traction = swing[movable], traction[movable]
        total_swing, total_traction = swing.sum(), traction.sum()
        estimated = 0.05 * math.sqrt(n)
        jt = jitter_tolerance * max(math.sqrt(estimated),
                                    min(10.0, estimated * total_traction / (n * n)))
        if total_traction > 0 and total_swing / total_traction > 2.0:
            efficiency = max(0.05, efficiency * 0.5)
            jt = max(jt, jitter_tolerance)
        target = jt * efficiency * total_traction / total_swing if total_swing > 0 else speed
        if total_swing > jt * total_traction:
            efficiency = max(0.05, efficiency * 0.7)
        elif speed < 1000:
            efficiency *= 1.3
        speed = min(max_speed, speed + min(target - speed, 0.5 * speed))
        node_swing = mass * np.linalg.norm(force - old, axis=1)
        factor = speed / (1.0 + np.sqrt(speed * node_swing))
        step = force * factor[:, None]
        step[~movable] = 0.0
        if max_step:
            length = np.linalg.norm(step, axis=1)
            too_far = length > max_step
            step[too_far] *= (max_step / length[too_far])[:, None]
        pos += step
        old = force
    return pos
