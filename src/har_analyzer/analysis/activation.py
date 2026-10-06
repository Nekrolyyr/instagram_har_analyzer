"""``analyze activation``: how far a post (or a set of posts) reached into the follow graph.

Levels for a seed set P (see ANALYSIS_PLAN.md §7):

- E0 owner audience: followers of the authors (owners and co-authors) of P
- E1 primary:        users who liked / commented on / reposted a post in P (authors excluded)
- E2 secondary:      followers of E1 users that are not in E1 (authors excluded)

All numbers come from the captured follow lists, so every level is reported with its coverage.
There is no combined score: run it again after collecting more data and compare with
``analyze report --history activation``.
"""

import json
import logging
import sqlite3
from collections import Counter
from pathlib import Path

from ..config import Paths
from . import config as analysis_config
from . import store

log = logging.getLogger(__name__)

PRIMARY_SQL = {
    "likes": "SELECT user_id FROM ds.likes WHERE media_pk IN (SELECT pk FROM temp.seed_media)",
    "comments": "SELECT user_id FROM ds.comments WHERE media_pk IN (SELECT pk FROM temp.seed_media)",
    "reposts": "SELECT user_id FROM ds.reposts WHERE media_pk IN (SELECT pk FROM temp.seed_media)",
}
MENTIONED_SQL = ("SELECT mentioned_user_id FROM ds.mentions WHERE source_type = 'comment' "
                 "AND mentioned_user_id IS NOT NULL AND media_pk IN (SELECT pk FROM temp.seed_media)")
# Metrics in the order they are printed.
METRICS = (
    "posts", "authors",
    "owner_audience", "owner_audience_reported", "owner_audience_coverage",
    "primary", "primary_in_audience", "primary_outside_audience", "primary_internal_follows",
    "primary_with_follower_list", "primary_follow_coverage", "primary_followers_coverage",
    "secondary_observed", "secondary_new_audience", "secondary_estimated", "secondary_via_2plus",
    "secondary_mean_via", "crosslinks", "crosslink_density",
    "activation_users", "activation_share",
)
MAX_PAIR_POSTS = 100


def _id_table(conn: sqlite3.Connection, name: str, ids) -> None:
    conn.execute(f"DROP TABLE IF EXISTS temp.{name}")
    conn.execute(f"CREATE TEMP TABLE {name} (pk TEXT PRIMARY KEY)")
    conn.executemany(f"INSERT OR IGNORE INTO temp.{name} VALUES (?)", [(i,) for i in ids])


def _followers(conn: sqlite3.Connection, table: str) -> dict[str, set[str]]:
    """followee -> captured followers, for the users in ``temp.<table>``."""
    out: dict[str, set[str]] = {}
    for follower, followee in conn.execute(
            f"SELECT follower_id, followee_id FROM ds.follows WHERE followee_id IN (SELECT pk FROM temp.{table})"):
        out.setdefault(followee, set()).add(follower)
    return out


def _edges_within(conn: sqlite3.Connection, table: str) -> int:
    return conn.execute(f"SELECT COUNT(*) FROM ds.follows WHERE follower_id IN (SELECT pk FROM temp.{table}) "
                        f"AND followee_id IN (SELECT pk FROM temp.{table})").fetchone()[0]


def _follower_counts(conn: sqlite3.Connection, table: str) -> dict[str, int | None]:
    return {r[0]: r[1] for r in conn.execute(
        f"SELECT user_id, follower_count FROM ds.users WHERE user_id IN (SELECT pk FROM temp.{table})")}


def _with_follower_list(conn: sqlite3.Connection, table: str) -> set[str]:
    return {r[0] for r in conn.execute(
        f"SELECT DISTINCT followee_id FROM ds.follows WHERE source = 'followers_list' "
        f"AND followee_id IN (SELECT pk FROM temp.{table})")}


def compute(conn: sqlite3.Connection, media_pks: list[str], cfg: dict) -> tuple[dict, dict]:
    """Metrics and the user levels for one seed set. Returns (metrics, levels)."""
    _id_table(conn, "seed_media", media_pks)
    authors = {r[0] for r in conn.execute(
        "SELECT owner_id FROM ds.media WHERE media_pk IN (SELECT pk FROM temp.seed_media) AND owner_id IS NOT NULL "
        "UNION SELECT user_id FROM ds.media_authors WHERE media_pk IN (SELECT pk FROM temp.seed_media)")}

    sources = [PRIMARY_SQL[k] for k in cfg["primary"]]
    if cfg["include_mentioned"]:
        sources.append(MENTIONED_SQL)
    e1 = {r[0] for sql in sources for r in conn.execute(sql) if r[0]} - authors

    _id_table(conn, "act_authors", authors)
    e0 = set().union(*_followers(conn, "act_authors").values()) - authors if cfg["owner_audience"] else set()
    author_counts = _follower_counts(conn, "act_authors")

    _id_table(conn, "act_e1", e1)
    e1_followers = _followers(conn, "act_e1")
    via = Counter(f for followers in e1_followers.values() for f in followers)
    e2 = set(via) - e1 - authors
    _id_table(conn, "act_e2", e2)
    e1_counts = _follower_counts(conn, "act_e1")
    e1_listed = _with_follower_list(conn, "act_e1")

    known = [c for c in e1_counts.values() if c is not None]
    collected = sum(len(e1_followers.get(u, ())) for u, c in e1_counts.items() if c)
    reported = sum(c for c in e1_counts.values() if c)
    audience_reported = sum(c for c in author_counts.values() if c)
    crosslinks = _edges_within(conn, "act_e2")
    reached = e0 | e1 | e2
    n_users = conn.execute("SELECT COUNT(*) FROM ds.users").fetchone()[0]

    def ratio(a, b):
        return round(a / b, 6) if b else None

    metrics = {
        "posts": len(media_pks),
        "authors": len(authors),
        "owner_audience": len(e0),
        "owner_audience_reported": audience_reported,
        "owner_audience_coverage": ratio(len(e0), audience_reported),
        "primary": len(e1),
        "primary_in_audience": len(e1 & e0),
        "primary_outside_audience": len(e1 - e0),
        "primary_internal_follows": _edges_within(conn, "act_e1"),
        "primary_with_follower_list": len(e1_listed),
        "primary_follow_coverage": ratio(len(e1_listed), len(e1)),
        "primary_followers_coverage": ratio(collected, reported),
        "secondary_observed": len(e2),
        "secondary_new_audience": len(e2 - e0),
        "secondary_estimated": sum(known),
        "secondary_via_2plus": sum(1 for u in e2 if via[u] >= 2),
        "secondary_mean_via": round(sum(via[u] for u in e2) / len(e2), 4) if e2 else None,
        "crosslinks": crosslinks,
        "crosslink_density": ratio(crosslinks, len(e2) * (len(e2) - 1)),
        "activation_users": len(reached),
        "activation_share": ratio(len(reached), n_users),
    }
    levels = {"authors": authors, "e0": e0, "e1": e1, "e2": e2, "via": via}
    return metrics, levels


def _jaccard(a: set, b: set) -> float | None:
    union = a | b
    return round(len(a & b) / len(union), 6) if union else None


def resolve_seeds(conn, media: list[str] | None, owners: list[str] | None, all_media: bool) -> tuple[str, list[str]]:
    """(seed definition, media_pks). The definition identifies comparable runs for --history."""
    if all_media:
        return "all", [r[0] for r in conn.execute("SELECT media_pk FROM ds.media ORDER BY media_pk")]
    if owners:
        ids = store.resolve_owners(conn, owners)
        names = sorted(o.strip().lstrip("@").lower() for o in owners)
        return "owner:" + ",".join(names), store.media_of_owners(conn, ids)
    pks = store.resolve_media(conn, media or [])
    return "media:" + ",".join(sorted(pks)), pks


def _usernames(conn, ids) -> dict[str, str]:
    _id_table(conn, "act_names", ids)
    return {r[0]: r[1] for r in conn.execute(
        "SELECT user_id, username FROM ds.users WHERE user_id IN (SELECT pk FROM temp.act_names)")}


def write_graphml(conn, levels: dict, out: Path) -> Path:
    try:
        import networkx as nx
    except ImportError:
        raise SystemExit("--graphml needs networkx: pip install -e \".[analysis]\"") from None
    nodes = levels["authors"] | levels["e0"] | levels["e1"] | levels["e2"]
    names = _usernames(conn, nodes)
    g = nx.DiGraph()
    for u in nodes:
        level = ("author" if u in levels["authors"] else "primary" if u in levels["e1"]
                 else "secondary" if u in levels["e2"] else "audience")
        g.add_node(u, username=names.get(u) or "", level=level, audience=u in levels["e0"],
                   via=levels["via"].get(u, 0))
    _id_table(conn, "act_nodes", nodes)
    g.add_edges_from(conn.execute("SELECT follower_id, followee_id FROM ds.follows "
                                  "WHERE follower_id IN (SELECT pk FROM temp.act_nodes) "
                                  "AND followee_id IN (SELECT pk FROM temp.act_nodes)").fetchall())
    out.parent.mkdir(parents=True, exist_ok=True)
    nx.write_graphml(g, out)
    return out


def _save(conn, run_id: int, seed: str, metrics: dict) -> None:
    conn.executemany("INSERT INTO activation_results VALUES (?, ?, ?, ?)",
                     [(run_id, seed, k, v) for k, v in metrics.items()])


def _save_users(conn, run_id: int, levels: dict) -> None:
    e0 = levels["e0"]
    rows = [(run_id, "*", u, 0, None, None) for u in e0]
    rows += [(run_id, "*", u, 1, None, int(u in e0)) for u in levels["e1"]]
    rows += [(run_id, "*", u, 2, levels["via"][u], int(u in e0)) for u in levels["e2"]]
    conn.executemany("INSERT INTO activation_users VALUES (?, ?, ?, ?, ?, ?)", rows)


def format_table(metrics: dict, title: str) -> str:
    lines = [title]
    for key in METRICS:
        value = metrics.get(key)
        shown = "-" if value is None else f"{value:.2%}" if key.endswith(("coverage", "share")) else \
            f"{value:.6f}" if key == "crosslink_density" else f"{value:,}" if isinstance(value, int) else f"{value}"
        lines.append(f"  {key:<28} {shown:>14}")
    return "\n".join(lines)


def run(paths: Paths, media: list[str] | None = None, owners: list[str] | None = None, all_media: bool = False,
        per_post: bool = False, out: Path | None = None, graphml: Path | None = None) -> dict:
    cfg = analysis_config.load(paths.root)["activation"]
    with store.opened(paths) as conn:
        definition, pks = resolve_seeds(conn, media, owners, all_media)
        if not pks:
            raise SystemExit(f"no media for {definition}")
        run_id = store.start_run(conn, "activation", {"seed_definition": definition, "per_post": per_post, **cfg})
        conn.executemany("INSERT INTO activation_seeds VALUES (?, ?, ?)", [(run_id, definition, pk) for pk in pks])

        metrics, levels = compute(conn, pks, cfg)
        _save(conn, run_id, "*", metrics)
        _save_users(conn, run_id, levels)
        result = {"run_id": run_id, "seed_definition": definition, "media": pks, "metrics": metrics}
        print(format_table(metrics, f"Activation run #{run_id} - {definition} ({len(pks)} posts)"))

        if per_post and len(pks) > 1:
            per = {}
            sets = {}
            codes = dict(conn.execute(f"SELECT media_pk, code FROM ds.media WHERE media_pk IN "
                                      f"({store.placeholders(pks)})", pks).fetchall())
            for pk in pks:
                m, lv = compute(conn, [pk], cfg)
                _save(conn, run_id, pk, m)
                per[pk] = m
                sets[pk] = (lv["e1"], lv["e2"])
            if len(pks) <= MAX_PAIR_POSTS:
                overlaps = {}
                for i, a in enumerate(pks):
                    for b in pks[i + 1:]:
                        pair = {"jaccard_primary": _jaccard(sets[a][0], sets[b][0]),
                                "jaccard_secondary": _jaccard(sets[a][1], sets[b][1])}
                        overlaps[f"{a}|{b}"] = pair
                        _save(conn, run_id, f"{a}|{b}", pair)
                result["overlaps"] = overlaps
            else:
                log.info("%d posts - pairwise overlaps are only computed for up to %d posts", len(pks), MAX_PAIR_POSTS)
            result["per_post"] = per
            print("\nPer post            primary  secondary  new_audience  crosslinks")
            for pk in sorted(pks, key=lambda p: -per[p]["primary"]):
                m = per[pk]
                print(f"  {codes.get(pk) or pk:<16} {m['primary']:>8,} {m['secondary_observed']:>10,} "
                      f"{m['secondary_new_audience']:>13,} {m['crosslinks']:>11,}")

        if graphml:
            log.info("GraphML written to %s", write_graphml(conn, levels, graphml))
        store.finish_run(conn, run_id, {"seed_definition": definition, "posts": len(pks),
                                        "primary": metrics["primary"],
                                        "secondary": metrics["secondary_observed"]})
    if out:
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(result, indent=1, ensure_ascii=False), encoding="utf-8")
        log.info("Report written to %s", out)
    return result
