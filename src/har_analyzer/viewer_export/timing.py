"""Activation times: when does a user "appear" on the time seeker?

- exact:   the user's earliest action with an exact time (``v_events``: post, comment, reply, mention)
- derived: activated by a neighbour with an *exact* time – one hop only, never from another derived
           time. The time is ``max(t_neighbour, t_lb(link))``: a like cannot precede the liked post.
- none:    no timed neighbour; the viewer activates these at the end of the timeline.
"""

import math
from datetime import datetime, timezone

import numpy as np

from .graph import UserGraph

NONE, EXACT, DERIVED = 0, 1, 2
DAY = 86400


def exact_times(conn) -> dict[str, int]:
    return dict(conn.execute("SELECT actor_id, MIN(occurred_at_unix) FROM ds.v_events "
                             "WHERE occurred_at_unix IS NOT NULL AND actor_id IS NOT NULL GROUP BY actor_id"))


def activation(graph: UserGraph, exact: dict[str, int], extra_users: list[str] = ()
               ) -> tuple[np.ndarray, np.ndarray]:
    """(t_act, kind) per graph index, followed by ``extra_users`` (protected users without links)."""
    ids = list(graph.ids) + list(extra_users)
    t = np.full(len(ids), math.inf)
    kind = np.zeros(len(ids), dtype=np.uint8)
    own = np.array([exact.get(u, math.inf) for u in ids], dtype=np.float64)
    has = np.isfinite(own)
    t[has] = own[has]
    kind[has] = EXACT
    for (a, b), link in graph.links.items():
        lb = link.t_lb if link.t_lb is not None else -math.inf
        if has[b] and not has[a]:
            t[a] = min(t[a], max(own[b], lb))
        if has[a] and not has[b]:
            t[b] = min(t[b], max(own[a], lb))
    derived = ~has & np.isfinite(t)
    kind[derived] = DERIVED
    return t, kind


def epoch(times: np.ndarray) -> int:
    """Time 0 of the bundle: midnight UTC before the first activation."""
    finite = times[np.isfinite(times)]
    if not len(finite):
        return 0
    return int(finite.min()) // DAY * DAY


def histogram(times: np.ndarray, kinds: np.ndarray) -> list[tuple[str, int, int]]:
    """(day, exact, derived) for every day from the first to the last activation."""
    finite = np.isfinite(times)
    if not finite.any():
        return []
    days = (times[finite] // DAY).astype(np.int64)
    k = kinds[finite]
    first, last = int(days.min()), int(days.max())
    exact = np.bincount(days[k == EXACT] - first, minlength=last - first + 1)
    derived = np.bincount(days[k == DERIVED] - first, minlength=last - first + 1)
    return [(datetime.fromtimestamp((first + i) * DAY, timezone.utc).strftime("%Y-%m-%d"), int(e), int(d))
            for i, (e, d) in enumerate(zip(exact, derived))]
