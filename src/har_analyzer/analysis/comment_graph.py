"""``analyze export-graph``: comments as a graph, weighted by their sentiment score (GraphML).

    post node  <-- comment edge (weight = sentiment -5 … 5) --  user node (comment author)
    user node  --  follows edge (unweighted) -->                 user node

Post nodes carry the author names and the post metadata, user nodes their profile counts. Scores
come from ``v_comment_scores`` in ``04_analysis.sqlite`` (the most recently used prompt per
dimension), so run ``analyze comments`` first. Follows edges are only written between users that
are in the graph.
"""

import logging
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from xml.sax.saxutils import escape, quoteattr

from ..config import Paths
from ..restructure.export import Pseudonymizer
from . import store

log = logging.getLogger(__name__)

MAX_CAPTION = 1000
MAX_TEXT = 500

NODE_KEYS = {
    "type": "string", "label": "string",
    # post
    "code": "string", "url": "string", "kind": "string", "owner": "string", "authors": "string",
    "caption": "string", "taken_at": "string", "like_count": "int", "comment_count": "int", "view_count": "int",
    "location": "string",
    # user
    "username": "string", "full_name": "string", "follower_count": "int", "following_count": "int",
    "is_verified": "boolean", "is_private": "boolean",
    # both
    "comments": "int", "mean_sentiment": "double",
}
EDGE_KEYS = {
    "relation": "string", "weight": "double", "sentiment": "double", "relevance": "double",
    "relevance_parent": "double", "rated": "boolean", "comments": "int",
    "comment_pk": "string", "text": "string", "created_at": "string", "is_reply": "boolean",
}

COMMENTS_SQL = """
SELECT c.comment_pk, c.media_pk, c.user_id, c.parent_comment_pk, c.text, c.created_at,
       s.sentiment, s.relevance, s.relevance_parent
  FROM ds.comments c
  LEFT JOIN v_comment_scores s ON s.comment_pk = c.comment_pk
 WHERE c.user_id IS NOT NULL AND c.media_pk IN (SELECT pk FROM temp.graph_media)
 ORDER BY c.media_pk, c.created_at, c.comment_pk
"""


def _iso(ts) -> str | None:
    return datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ") if ts else None


def _clip(text: str | None, n: int) -> str | None:
    if text is None:
        return None
    text = " ".join(text.split())
    return text if len(text) <= n else text[:n - 1] + "…"


def _mean(values) -> float | None:
    values = [v for v in values if v is not None]
    return round(sum(values) / len(values), 4) if values else None


def _id_table(conn, name: str, ids) -> None:
    conn.execute(f"DROP TABLE IF EXISTS temp.{name}")
    conn.execute(f"CREATE TEMP TABLE {name} (pk TEXT PRIMARY KEY)")
    conn.executemany(f"INSERT OR IGNORE INTO temp.{name} VALUES (?)", [(i,) for i in ids])


class GraphMLWriter:
    """Typed GraphML (Gephi, yEd, networkx, igraph). Only attributes with a value are written."""

    def __init__(self, directed: bool = True):
        self.lines = ['<?xml version="1.0" encoding="UTF-8"?>',
                      '<graphml xmlns="http://graphml.graphdrawing.org/xmlns">']
        for name, typ in NODE_KEYS.items():
            self.lines.append(f'  <key id="n_{name}" for="node" attr.name="{name}" attr.type="{typ}"/>')
        for name, typ in EDGE_KEYS.items():
            self.lines.append(f'  <key id="e_{name}" for="edge" attr.name="{name}" attr.type="{typ}"/>')
        self.lines.append(f'  <graph id="comments" edgedefault="{"directed" if directed else "undirected"}">')
        self.edges = 0

    @staticmethod
    def _data(prefix: str, attrs: dict) -> str:
        out = []
        for key, value in attrs.items():
            if value is None:
                continue
            if isinstance(value, bool):
                value = "true" if value else "false"
            out.append(f'<data key="{prefix}_{key}">{escape(str(value))}</data>')
        return "".join(out)

    def node(self, node_id: str, **attrs) -> None:
        self.lines.append(f"    <node id={quoteattr(node_id)}>{self._data('n', attrs)}</node>")

    def edge(self, source: str, target: str, **attrs) -> None:
        self.edges += 1
        self.lines.append(f"    <edge id=\"e{self.edges}\" source={quoteattr(source)} target={quoteattr(target)}>"
                          f"{self._data('e', attrs)}</edge>")

    def write(self, path: Path) -> Path:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("\n".join(self.lines + ["  </graph>", "</graphml>"]), encoding="utf-8")
        return path


def build(conn, media_pks: list[str], aggregate: bool = False, include_unrated: bool = False,
          pseudo: Pseudonymizer | None = None) -> tuple[GraphMLWriter, dict]:
    p = pseudo or (lambda v: v)

    def name(username):
        return None if username is None else ("u_" + pseudo(username) if pseudo else username)

    _id_table(conn, "graph_media", media_pks)
    comments = [dict(r) for r in conn.execute(COMMENTS_SQL)]
    if not include_unrated:
        comments = [c for c in comments if c["sentiment"] is not None]
    users = {c["user_id"] for c in comments}
    posts = sorted({c["media_pk"] for c in comments})

    by_post, by_user = defaultdict(list), defaultdict(list)
    for c in comments:
        by_post[c["media_pk"]].append(c["sentiment"])
        by_user[c["user_id"]].append(c["sentiment"])

    g = GraphMLWriter()
    _id_table(conn, "graph_posts", posts)
    authors = defaultdict(list)
    for media_pk, username, role in conn.execute(
            """SELECT a.media_pk, u.username, a.role FROM ds.media_authors a
                 LEFT JOIN ds.users u ON u.user_id = a.user_id
                WHERE a.media_pk IN (SELECT pk FROM temp.graph_posts)
                ORDER BY a.media_pk, a.role DESC, u.username"""):        # owner before coauthor
        if username:
            authors[media_pk].append(name(username))
    for r in conn.execute("""SELECT m.*, u.username AS owner_username FROM ds.media m
                               LEFT JOIN ds.users u ON u.user_id = m.owner_id
                              WHERE m.media_pk IN (SELECT pk FROM temp.graph_posts)"""):
        owner = name(r["owner_username"])
        g.node(f"m:{r['media_pk']}", type="post", label=f"{owner or '?'} {r['code'] or r['media_pk']}",
               code=r["code"], url=f"https://www.instagram.com/p/{r['code']}/" if r["code"] else None,
               kind=r["kind"], owner=owner, authors=", ".join(authors.get(r["media_pk"], [])) or owner,
               caption=_clip(r["caption"], MAX_CAPTION), taken_at=_iso(r["taken_at"]),
               like_count=r["like_count"], comment_count=r["comment_count"], view_count=r["view_count"],
               location=r["location_name"], comments=len(by_post[r["media_pk"]]),
               mean_sentiment=_mean(by_post[r["media_pk"]]))

    _id_table(conn, "graph_users", users)
    for r in conn.execute("SELECT * FROM ds.users WHERE user_id IN (SELECT pk FROM temp.graph_users)"):
        username = name(r["username"])
        g.node(f"u:{p(r['user_id'])}", type="user", label=username or p(r["user_id"]), username=username,
               full_name=None if pseudo else r["full_name"], follower_count=r["follower_count"],
               following_count=r["following_count"],
               is_verified=None if r["is_verified"] is None else bool(r["is_verified"]),
               is_private=None if r["is_private"] is None else bool(r["is_private"]),
               comments=len(by_user[r["user_id"]]), mean_sentiment=_mean(by_user[r["user_id"]]))

    def scores(c):
        return {"sentiment": c["sentiment"], "relevance": c["relevance"], "relevance_parent": c["relevance_parent"]}

    if aggregate:
        pairs = defaultdict(list)
        for c in comments:
            pairs[(c["user_id"], c["media_pk"])].append(c)
        for (user_id, media_pk), cs in pairs.items():
            sentiment = _mean(c["sentiment"] for c in cs)
            g.edge(f"u:{p(user_id)}", f"m:{media_pk}", relation="comment", rated=sentiment is not None,
                   weight=sentiment if sentiment is not None else 0.0, sentiment=sentiment,
                   relevance=_mean(c["relevance"] for c in cs), comments=len(cs))
    else:
        for c in comments:
            rated = c["sentiment"] is not None
            g.edge(f"u:{p(c['user_id'])}", f"m:{c['media_pk']}", relation="comment", rated=rated,
                   weight=c["sentiment"] if rated else 0.0, **scores(c), comment_pk=c["comment_pk"],
                   text=_clip(c["text"], MAX_TEXT), created_at=_iso(c["created_at"]),
                   is_reply=c["parent_comment_pk"] is not None)
    comment_edges = g.edges

    for follower, followee in conn.execute(
            """SELECT follower_id, followee_id FROM ds.follows
                WHERE follower_id IN (SELECT pk FROM temp.graph_users)
                  AND followee_id IN (SELECT pk FROM temp.graph_users)"""):
        g.edge(f"u:{p(follower)}", f"u:{p(followee)}", relation="follows")

    stats = {"posts": len(posts), "users": len(users), "comment_edges": comment_edges,
             "follow_edges": g.edges - comment_edges,
             "rated_comments": sum(1 for c in comments if c["sentiment"] is not None),
             "unrated_comments": sum(1 for c in comments if c["sentiment"] is None)}
    return g, stats


def run(paths: Paths, media: list[str] | None = None, owners: list[str] | None = None, all_media: bool = False,
        aggregate: bool = False, include_unrated: bool = False, pseudonymize: bool = False,
        out: Path | None = None) -> Path:
    with store.opened(paths) as conn:
        if media:
            pks = store.resolve_media(conn, media)
        elif owners:
            pks = store.media_of_owners(conn, store.resolve_owners(conn, owners))
        else:                                                     # default and --all: every post with comments
            pks = [r[0] for r in conn.execute("SELECT DISTINCT media_pk FROM ds.comments WHERE media_pk IS NOT NULL")]
        rated = conn.execute("SELECT COUNT(*) FROM v_comment_scores WHERE sentiment IS NOT NULL").fetchone()[0]
        if not rated and not include_unrated:
            raise SystemExit("no sentiment scores yet – run 'har-analyzer analyze comments' first "
                             "(or use --include-unrated)")
        graph, stats = build(conn, pks, aggregate, include_unrated, Pseudonymizer() if pseudonymize else None)
    name = "comment_graph" + ("_aggregated" if aggregate else "") + ("_pseudonymized" if pseudonymize else "")
    path = graph.write(out or paths.export / "comment_graph" / f"{name}.graphml")
    log.info("Comment graph: %d posts, %d users, %d comment edges (%d rated, %d unrated), %d follows edges -> %s",
             stats["posts"], stats["users"], stats["comment_edges"], stats["rated_comments"],
             stats["unrated_comments"], stats["follow_edges"], path)
    return path
