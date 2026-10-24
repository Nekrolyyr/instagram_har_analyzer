"""Community placement: one sphere per community, centres found by stress minimisation in 3D.

Target distance of two communities (radii R):

    D(A,B) = (R_A + R_B) · (1 − overlap) · (1 + push · hostile/5) · (1 − pull · supportive/5)

so overlapping communities interpenetrate, hostile ones keep apart and supportive ones come closer.
Pairs with neither overlap nor sentiment only repel (one-sided penalty below D); a weak gravity keeps
the whole set together. An optional axis term pulls each community along x by its mean sentiment
towards the GSF (supportive → +x). Minimised with Adam in units of the mean radius; deterministic.
"""

import math

import numpy as np


def radii(member_radii: list[np.ndarray], margin: float, packing: float = 1.8) -> np.ndarray:
    """Sphere radius per community from the volume of its nodes (loose packing)."""
    return np.array([packing * float(np.cbrt(((r + margin) ** 3).sum())) if len(r) else 1.0 for r in member_radii])


def target_distances(radius: np.ndarray, overlap: dict, sentiment: dict, push: float, pull: float
                     ) -> tuple[np.ndarray, np.ndarray]:
    """(D, related): target distances and whether a pair is tied by overlap or sentiment."""
    c = len(radius)
    d = radius[:, None] + radius[None, :]
    related = np.zeros((c, c), dtype=bool)
    for (a, b), ov in overlap.items():
        d[a, b] = d[b, a] = d[a, b] * (1.0 - min(0.9, ov))
        related[a, b] = related[b, a] = True
    for (a, b), s in sentiment.items():
        factor = (1 + push * max(0.0, -s) / 5) * (1 - pull * max(0.0, s) / 5)
        d[a, b] = d[b, a] = d[a, b] * factor
        related[a, b] = related[b, a] = True
    np.fill_diagonal(d, 0.0)
    return d, related


def symmetric_sentiment(matrix: dict) -> dict[tuple[int, int], float]:
    """Comment-weighted mean of both directions, keyed (a < b)."""
    acc: dict[tuple[int, int], list[float]] = {}
    for (a, b), stat in matrix.items():
        key = (min(a, b), max(a, b))
        total, n = acc.get(key, (0.0, 0))
        acc[key] = (total + stat.total, n + stat.n)
    return {k: t / n for k, (t, n) in acc.items() if n}


def place(radius: np.ndarray, overlap: dict, sentiment_sym: dict, mean_sentiment: list[float | None],
          *, push: float, pull: float, axis: float, seed: int, steps: int = 3000) -> np.ndarray:
    c = len(radius)
    if c == 0:
        return np.zeros((0, 3))
    if c == 1:
        return np.zeros((1, 3))
    unit = float(radius.mean())
    r = radius / unit
    target, related = target_distances(r, {k: v.overlap for k, v in overlap.items()}, sentiment_sym, push, pull)
    weight = np.where(related, 1.0 / np.maximum(target, 1e-3) ** 2, 0.0)
    floor_weight = 1.0 / np.maximum(target, 1e-3) ** 2
    extent = float(np.cbrt((r ** 3).sum())) * 2.0
    rng = np.random.default_rng(seed)
    x = rng.normal(size=(c, 3)) * extent / 2
    axis_target = np.array([np.nan if m is None else m / 5 * extent for m in mean_sentiment])
    has_axis = np.isfinite(axis_target)
    size = r ** 3 / (r ** 3).mean()
    gravity = 0.02 / max(extent, 1.0) ** 2

    m1 = np.zeros_like(x)
    m2 = np.zeros_like(x)
    lr, b1, b2 = 0.05 * extent, 0.9, 0.999
    for step in range(1, steps + 1):
        delta = x[:, None, :] - x[None, :, :]
        dist = np.sqrt((delta ** 2).sum(-1)) + np.eye(c)
        diff = dist - target
        coef = np.where(related, weight * diff, floor_weight * np.minimum(diff, 0.0))
        np.fill_diagonal(coef, 0.0)
        grad = 2 * (coef / dist)[..., None] * delta
        grad = grad.sum(1)
        grad += 2 * gravity * size[:, None] * x
        if axis and has_axis.any():
            g = np.zeros(c)
            g[has_axis] = 2 * axis / extent ** 2 * size[has_axis] * (x[has_axis, 0] - axis_target[has_axis])
            grad[:, 0] += g
        m1 = b1 * m1 + (1 - b1) * grad
        m2 = b2 * m2 + (1 - b2) * grad ** 2
        rate = lr * (1 - step / (steps + 1))
        x -= rate * (m1 / (1 - b1 ** step)) / (np.sqrt(m2 / (1 - b2 ** step)) + 1e-12)
    x -= x.mean(0)
    return x * unit


def stress(x: np.ndarray, target: np.ndarray, related: np.ndarray) -> float:
    d = np.sqrt(((x[:, None, :] - x[None, :, :]) ** 2).sum(-1))
    mask = np.triu(related, 1)
    return float(((d - target)[mask] ** 2 / np.maximum(target[mask], 1e-9) ** 2).sum()) if mask.any() else math.nan
