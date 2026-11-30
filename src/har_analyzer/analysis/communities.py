"""``analyze communities``: communities of users with similar local networks (cosine similarity).

Every user becomes a sparse vector over prefixed features (ANALYSIS_PLAN.md §6.1):

    o:<id>  follows <id>             i:<id>  is followed by <id>
    m:<pk>  engaged with post <pk>   w:<id>  engaged with posts of <id>     u:<id>  mentions <id>

A comment counts ``1 + comment_sentiment * sentiment / 5`` (sentiment -5 … +5, unrated comments count 1),
so a hostile comment is a negative engagement: it lowers the cosine to the users who engage positively
with the same post or owner and pushes the commenter out of their community.

Hub features (shared by more than ``max_df`` of the users) are dropped, the rest is weighted with
TF-IDF and the block weights, and every vector is L2-normalised. The cosine of two users is then a
dot product, computed over an inverted index so that only users sharing a feature are compared.
Pairs at or above the threshold form the similarity graph; its connected components or Louvain
communities are the result.

Leaves of the user graph (users linked to one other account only) mostly have too few features to be
clustered. With ``absorb_leaves`` an unclustered leaf joins the community of its only neighbour – the
same leaves the viewer export absorbs (``viewer_export.absorb``), so the analysis and the viewer agree.
A leaf whose engagement with its host is negative on balance (hostile comments) is not absorbed.
"""

import json
import logging
import math
from collections import Counter, defaultdict
from pathlib import Path

from ..config import Paths
from ..viewer_export import absorb
from . import config as analysis_config
from . import store

log = logging.getLogger(__name__)

# (user_id, media_pk, weight) of every engagement; a comment is weighted by its sentiment (:k = comment_sentiment)
ENGAGEMENTS = """SELECT user_id, media_pk, 1.0 AS w FROM ds.likes
                 UNION ALL SELECT c.user_id, c.media_pk, 1.0 + :k * COALESCE(s.sentiment, 0) / 5.0
                             FROM ds.comments c LEFT JOIN v_comment_scores s USING (comment_pk)
                 UNION ALL SELECT user_id, media_pk, 1.0 FROM ds.reposts"""
BLOCK_SQL = {
    "follows_out": "SELECT follower_id, 'o:' || followee_id, 1 FROM ds.follows",
    "follows_in": "SELECT followee_id, 'i:' || follower_id, 1 FROM ds.follows",
    "engaged_media": f"SELECT user_id, 'm:' || media_pk, SUM(w) FROM ({ENGAGEMENTS}) GROUP BY 1, 2",
    "engaged_owner": f"""SELECT e.user_id, 'w:' || m.owner_id, SUM(e.w) FROM ({ENGAGEMENTS}) e
                          JOIN ds.media m ON m.media_pk = e.media_pk
                         WHERE m.owner_id IS NOT NULL AND m.owner_id != e.user_id GROUP BY 1, 2""",
    "mentions": """SELECT author_id, 'u:' || mentioned_user_id, COUNT(*) FROM ds.mentions
                    WHERE author_id IS NOT NULL AND mentioned_user_id IS NOT NULL
                      AND author_id != mentioned_user_id GROUP BY 1, 2""",
}
FEATURE_LABELS = {"o": "follows @{}", "i": "followed by @{}", "m": "post {}", "w": "engages with @{}",
                  "u": "mentions @{}"}


def load_features(conn, weights: dict, comment_sentiment: float = 0.0) -> dict[str, dict[str, float]]:
    """user -> {feature: block weight * count} for the blocks with a weight > 0. Engagements are summed with
    sentiment-weighted comments, so a feature can be negative."""
    users: dict[str, dict[str, float]] = defaultdict(dict)
    for block, sql in BLOCK_SQL.items():
        w = weights.get(block, 0)
        if not w:
            continue
        for user, feature, count in conn.execute(sql, {"k": comment_sentiment}):
            if user:
                users[user][feature] = users[user].get(feature, 0) + w * count
    return users


def vectorize(users: dict[str, dict[str, float]], max_df: float, min_features: int):
    """Hub pruning, TF-IDF and L2 normalisation. Returns (vectors of eligible users, df, pruned hubs)."""
    n = len(users)
    df = Counter(f for feats in users.values() for f in feats)
    limit = max_df * n
    hubs = {f for f, c in df.items() if c > limit}
    vectors = {}
    for user, feats in users.items():
        vec = {f: v * math.log(n / df[f]) for f, v in feats.items() if f not in hubs}
        vec = {f: v for f, v in vec.items() if v != 0}       # negative: hostile engagement
        if len(vec) < min_features:
            continue
        norm = math.sqrt(sum(v * v for v in vec.values()))
        vectors[user] = {f: v / norm for f, v in vec.items()}
    return vectors, df, hubs


def similar_pairs(vectors: dict[str, dict[str, float]], threshold: float) -> list[tuple[str, str, float]]:
    """All pairs with cosine >= threshold, via an inverted index (only users sharing a feature meet)."""
    ids = sorted(vectors)
    index = {u: i for i, u in enumerate(ids)}
    postings: dict[str, list[tuple[int, float]]] = defaultdict(list)
    for u in ids:
        for f, w in vectors[u].items():
            postings[f].append((index[u], w))
    pairs = []
    for i, u in enumerate(ids):
        acc: dict[int, float] = defaultdict(float)
        for f, w in vectors[u].items():
            for j, wj in postings[f]:
                if j > i:
                    acc[j] += w * wj
        for j, s in acc.items():
            if s >= threshold - 1e-12:
                pairs.append((u, ids[j], min(s, 1.0)))
    return pairs


def _components(nodes, edges) -> list[set[str]]:
    parent = {u: u for u in nodes}

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    for a, b, _ in edges:
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[ra] = rb
    groups = defaultdict(set)
    for u in nodes:
        groups[find(u)].add(u)
    return list(groups.values())


def cluster(edges: list[tuple[str, str, float]], method: str, seed: int) -> tuple[list[set[str]], float | None]:
    """Communities of the similarity graph (only users with at least one edge) and the modularity."""
    nodes = {u for a, b, _ in edges for u in (a, b)}
    try:
        import networkx as nx
    except ImportError:
        if method == "louvain":
            raise SystemExit("--method louvain needs networkx: pip install -e \".[analysis]\" "
                             "(or use --method components)") from None
        return _components(nodes, edges), None
    g = nx.Graph()
    g.add_weighted_edges_from(edges)
    if method == "louvain":
        groups = [set(c) for c in nx.community.louvain_communities(g, weight="weight", seed=seed)]
    else:
        groups = [set(c) for c in nx.connected_components(g)]
    modularity = nx.community.modularity(g, groups, weight="weight") if g.number_of_edges() else None
    return groups, modularity


def _names(conn, ids) -> dict[str, str]:
    ids = list(ids)
    out = {}
    for i in range(0, len(ids), 900):
        chunk = ids[i:i + 900]
        out.update(conn.execute(f"SELECT user_id, username FROM ds.users WHERE user_id IN "
                                f"({store.placeholders(chunk)})", chunk).fetchall())
    return out


def _codes(conn, pks) -> dict[str, str]:
    pks = list(pks)
    out = {}
    for i in range(0, len(pks), 900):
        chunk = pks[i:i + 900]
        out.update(conn.execute(f"SELECT media_pk, code FROM ds.media WHERE media_pk IN "
                                f"({store.placeholders(chunk)})", chunk).fetchall())
    return out


def label_features(conn, features: list[str]) -> list[str]:
    users = _names(conn, [f[2:] for f in features if f[0] in "oiwu"])
    codes = _codes(conn, [f[2:] for f in features if f[0] == "m"])
    lookup = {**users, **codes}
    return [FEATURE_LABELS[f[0]].format(lookup.get(f[2:]) or f[2:]) for f in features]


def _mean_sentiment(conn, members: set[str]) -> float | None:
    members = list(members)
    total, n = 0.0, 0
    for i in range(0, len(members), 900):
        chunk = members[i:i + 900]
        row = conn.execute(f"""SELECT SUM(s.sentiment), COUNT(s.sentiment) FROM v_comment_scores s
                               JOIN ds.comments c ON c.comment_pk = s.comment_pk
                              WHERE c.user_id IN ({store.placeholders(chunk)})""", chunk).fetchone()
        total += row[0] or 0
        n += row[1] or 0
    return round(total / n, 3) if n else None


def absorbed_leaves(membership: dict[str, int], hosts: dict[str, str]) -> dict[str, str]:
    """leaf -> host for the unclustered leaves whose host is in a community (one pass: no chains)."""
    return {leaf: host for leaf, host in hosts.items() if leaf not in membership and host in membership}


def hostile_leaves(users: dict[str, dict[str, float]], hosts: dict[str, str]) -> set[str]:
    """Leaves whose engagement with their host's posts (or the host's with theirs) is negative on balance."""
    return {leaf for leaf, host in hosts.items()
            if users.get(leaf, {}).get("w:" + host, 0) < 0 or users.get(host, {}).get("w:" + leaf, 0) < 0}


def summarize(conn, groups, edges, vectors, min_size: int, hosts: dict[str, str] | None = None
              ) -> tuple[dict[str, int], dict[str, str], list[dict]]:
    """Membership (user -> community id, absorbed leaves included), the absorbed leaves (leaf -> host) and one
    summary per community, largest first. ``size`` counts the similarity members; the mean sentiment is over
    all members."""
    groups = sorted((g for g in groups if len(g) >= min_size), key=lambda g: (-len(g), min(g)))
    membership = {u: cid for cid, g in enumerate(groups, 1) for u in g}
    absorbed = absorbed_leaves(membership, hosts or {})
    leaves = defaultdict(set)
    for leaf, host in absorbed.items():
        leaves[membership[host]].add(leaf)
    membership.update({leaf: membership[host] for leaf, host in absorbed.items()})
    inside = defaultdict(list)
    degree = Counter()
    for a, b, s in edges:
        degree[a] += 1
        degree[b] += 1
        if membership.get(a) is not None and membership.get(a) == membership.get(b):
            inside[membership[a]].append(s)
    summaries = []
    for cid, members in enumerate(groups, 1):
        weight = Counter()
        for u in members:
            weight.update(vectors[u])
        top = [f for f, _ in weight.most_common(8)]
        top_users = sorted(members, key=lambda u: (-degree[u], u))[:5]
        names = _names(conn, top_users)
        sims = inside[cid]
        pairs = len(members) * (len(members) - 1) / 2
        summaries.append({
            "community_id": cid, "size": len(members),
            "density": round(len(sims) / pairs, 4) if pairs else None,
            "mean_similarity": round(sum(sims) / len(sims), 4) if sims else None,
            "mean_sentiment": _mean_sentiment(conn, members | leaves[cid]),
            "n_absorbed": len(leaves[cid]),
            "top_features": label_features(conn, top),
            "top_users": [names.get(u) or u for u in top_users],
        })
    return membership, absorbed, summaries


def write_graphml(conn, vectors, edges, membership, out: Path) -> Path:
    import networkx as nx

    names = _names(conn, vectors)
    g = nx.Graph()
    for u, vec in vectors.items():
        g.add_node(u, username=names.get(u) or "", community=membership.get(u, -1), n_features=len(vec))
    g.add_weighted_edges_from(edges)
    out.parent.mkdir(parents=True, exist_ok=True)
    nx.write_graphml(g, out)
    return out


def sweep(edges, vectors, thresholds, method, seed, min_size) -> list[dict]:
    rows = []
    for t in sorted(thresholds):
        kept = [e for e in edges if e[2] >= t - 1e-12]
        groups, modularity = cluster(kept, method, seed)
        big = [g for g in groups if len(g) >= min_size]
        rows.append({"threshold": t, "edges": len(kept), "communities": len(big),
                     "largest": max((len(g) for g in big), default=0),
                     "clustered": sum(len(g) for g in big), "eligible": len(vectors),
                     "modularity": None if modularity is None else round(modularity, 4)})
    return rows


def run(paths: Paths, thresholds: list[float] | None = None, method: str | None = None,
        min_features: int | None = None, max_df: float | None = None, graphml: Path | None = None,
        absorb_leaves: bool | None = None) -> dict:
    cfg = analysis_config.load(paths.root)["communities"]
    thresholds = thresholds or [cfg["threshold"]]
    method = method or cfg["method"]
    min_features = cfg["min_features"] if min_features is None else min_features
    max_df = cfg["max_df"] if max_df is None else max_df
    absorb_leaves = cfg["absorb_leaves"] if absorb_leaves is None else absorb_leaves
    with store.opened(paths) as conn:
        users = load_features(conn, cfg["weights"], cfg["comment_sentiment"])
        vectors, df, hubs = vectorize(users, max_df, min_features)
        log.info("%d users with features, %d hub features dropped, %d users with >= %d features",
                 len(users), len(hubs), len(vectors), min_features)
        edges = similar_pairs(vectors, min(thresholds))
        log.info("%d user pairs with cosine >= %.2f", len(edges), min(thresholds))

        if len(thresholds) > 1:
            rows = sweep(edges, vectors, thresholds, method, cfg["seed"], cfg["min_size"])
            print(f"Threshold sweep ({method}, {len(vectors)} eligible users)")
            print("  threshold     edges  communities  largest  clustered  modularity")
            for r in rows:
                mod = "-" if r["modularity"] is None else f"{r['modularity']:.3f}"
                print(f"  {r['threshold']:>9.2f} {r['edges']:>9,} {r['communities']:>12,} {r['largest']:>8,} "
                      f"{r['clustered']:>10,} {mod:>11}")
            print("Pick a threshold and run again with a single --threshold to store the communities.")
            return {"sweep": rows}

        threshold = thresholds[0]
        influencer_min = analysis_config.load(paths.root)["viewer"]["influencer_min"]
        params = {"threshold": threshold, "method": method, "min_features": min_features, "max_df": max_df,
                  "weights": cfg["weights"], "comment_sentiment": cfg["comment_sentiment"], "min_size": cfg["min_size"], "seed": cfg["seed"],
                  "absorb_leaves": absorb_leaves, "influencer_min": influencer_min}
        run_id = store.start_run(conn, "communities", params)
        groups, modularity = cluster(edges, method, cfg["seed"])
        hosts = absorb.leaf_hosts(conn, paths.whitelist, influencer_min) if absorb_leaves else {}
        hostile = hostile_leaves(users, hosts)
        if hostile:
            log.info("%d leaves not absorbed: their comments on the host are hostile", len(hostile))
        hosts = {leaf: host for leaf, host in hosts.items() if leaf not in hostile}
        membership, absorbed, summaries = summarize(conn, groups, edges, vectors, cfg["min_size"], hosts)

        degree, sim_sum = Counter(), Counter()
        for a, b, s in edges:
            for u in (a, b):
                degree[u] += 1
                sim_sum[u] += s
        # eligible users, then the absorbed leaves that had too few features to be eligible
        rows = list(vectors) + [u for u in absorbed if u not in vectors]
        conn.executemany("INSERT INTO community_membership (run_id, user_id, community_id, degree, mean_similarity, "
                         "n_features, absorbed_via) VALUES (?, ?, ?, ?, ?, ?, ?)", [
            (run_id, u, membership.get(u), degree[u], round(sim_sum[u] / degree[u], 4) if degree[u] else None,
             len(vectors[u]) if u in vectors else len(users.get(u, ())), absorbed.get(u)) for u in rows])
        conn.executemany("INSERT INTO community_summary (run_id, community_id, size, density, mean_similarity, "
                         "mean_sentiment, top_features, top_users, n_absorbed) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)", [
            (run_id, s["community_id"], s["size"], s["density"], s["mean_similarity"], s["mean_sentiment"],
             json.dumps(s["top_features"], ensure_ascii=False), json.dumps(s["top_users"], ensure_ascii=False),
             s["n_absorbed"]) for s in summaries])
        conn.executemany("INSERT INTO similarity_edges VALUES (?, ?, ?, ?)",
                         [(run_id, a, b, round(s, 6)) for a, b, s in edges])
        clustered = len(membership) - len(absorbed)
        summary = {"eligible": len(vectors), "insufficient_data": len(users) - len(vectors), "edges": len(edges),
                   "communities": len(summaries), "clustered": clustered, "absorbed": len(absorbed),
                   "modularity": None if modularity is None else round(modularity, 4)}
        store.finish_run(conn, run_id, summary)

        print(f"Communities run #{run_id} - {method}, threshold {threshold}: {len(summaries)} communities, "
              f"{clustered:,} of {len(vectors):,} eligible users clustered "
              f"({len(users) - len(vectors):,} users with fewer than {min_features} features left out)"
              + (f"; {len(absorbed):,} leaves added to the community of their only neighbour" if absorb_leaves else ""))
        for s in summaries[:15]:
            sent = "" if s["mean_sentiment"] is None else f", sentiment {s['mean_sentiment']:+.2f}"
            leaves = f" + {s['n_absorbed']} leaves" if s["n_absorbed"] else ""
            print(f"  #{s['community_id']:<3} {s['size']:>5} users{leaves}, density {s['density']}{sent}")
            print(f"       {', '.join(s['top_users'])}")
            print(f"       {'; '.join(s['top_features'][:5])}")
        if graphml:
            log.info("GraphML written to %s", write_graphml(conn, vectors, edges, membership, graphml))
        return {"run_id": run_id, **summary, "summaries": summaries}
