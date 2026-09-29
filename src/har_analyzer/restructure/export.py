"""Export the dataset for other analysis tools: CSV, Parquet (needs pyarrow) and GraphML."""

import csv
import hashlib
import logging
import secrets
import sqlite3
from pathlib import Path
from xml.sax.saxutils import escape, quoteattr

from ..common.db import connect
from ..config import Paths

log = logging.getLogger(__name__)

TABLES = ("users", "media", "comments", "follows", "likes", "reposts", "media_authors", "media_tags",
          "related_accounts", "mentions")
VIEWS = ("v_profile", "v_media", "v_coverage", "v_events")
# Views whose id lists are JSON arrays cannot be pseudonymized column-wise.
JSON_VIEWS = frozenset({"v_profile", "v_media", "v_coverage"})

ID_COLUMNS = frozenset({"user_id", "owner_id", "follower_id", "followee_id", "related_user_id", "fbid_v2",
                        "actor_id", "target_user_id", "author_id", "mentioned_user_id"})
NAME_COLUMNS = frozenset({"username", "owner_username", "label", "mentioned_username"})
DROPPED_WHEN_PSEUDONYMIZED = frozenset({"full_name", "biography", "external_url"})


class Pseudonymizer:
    """Replace user ids / usernames by salted hashes (stable within one export)."""

    def __init__(self, salt: str | None = None):
        self.salt = salt or secrets.token_hex(16)

    def __call__(self, value) -> str | None:
        if value is None:
            return None
        return hashlib.sha256(f"{self.salt}:{value}".encode()).hexdigest()[:16]

    def row(self, columns: list[str], row: tuple) -> tuple[list[str], tuple]:
        out_cols, out = [], []
        for col, val in zip(columns, row):
            if col in DROPPED_WHEN_PSEUDONYMIZED:
                continue
            if col in ID_COLUMNS:
                val = self(val)
            elif col in NAME_COLUMNS:
                val = None if val is None else "u_" + self(val)
            out_cols.append(col)
            out.append(val)
        return out_cols, tuple(out)


def _rows(conn: sqlite3.Connection, table: str, pseudo: Pseudonymizer | None):
    cur = conn.execute(f"SELECT * FROM {table}")
    columns = [d[0] for d in cur.description]
    if table in JSON_VIEWS and pseudo:
        return None, None
    rows = cur.fetchall()
    if pseudo:
        pairs = [pseudo.row(columns, tuple(r)) for r in rows]
        columns = pairs[0][0] if pairs else [c for c in columns if c not in DROPPED_WHEN_PSEUDONYMIZED]
        rows = [p[1] for p in pairs]
    return columns, rows


def export_csv(conn, out: Path, pseudo) -> list[Path]:
    written = []
    for table in TABLES + VIEWS:
        columns, rows = _rows(conn, table, pseudo)
        if columns is None:
            continue
        path = out / f"{table}.csv"
        with path.open("w", newline="", encoding="utf-8") as fh:
            writer = csv.writer(fh)
            writer.writerow(columns)
            writer.writerows(rows)
        written.append(path)
    return written


def export_parquet(conn, out: Path, pseudo) -> list[Path]:
    try:
        import pyarrow as pa
        import pyarrow.parquet as pq
    except ImportError as exc:
        raise SystemExit("Parquet export needs pyarrow: pip install -e .[export]") from exc
    written = []
    for table in TABLES + VIEWS:
        columns, rows = _rows(conn, table, pseudo)
        if columns is None:
            continue
        data = {c: [r[i] for r in rows] for i, c in enumerate(columns)}
        path = out / f"{table}.parquet"
        pq.write_table(pa.table(data), path)
        written.append(path)
    return written


def export_graphml(conn, out: Path, pseudo) -> list[Path]:
    """One graph: user + media nodes; follows/likes/comments/reposts/authored/tagged/related edges."""
    p = pseudo or (lambda v: v)
    node_attrs = {"type": "string", "label": "string", "kind": "string", "follower_count": "int",
                  "like_count": "int", "comment_count": "int"}
    edge_attrs = {"relation": "string", "weight": "int"}
    lines = ['<?xml version="1.0" encoding="UTF-8"?>',
             '<graphml xmlns="http://graphml.graphdrawing.org/xmlns">']
    for name, typ in node_attrs.items():
        lines.append(f'  <key id="{name}" for="node" attr.name="{name}" attr.type="{typ}"/>')
    for name, typ in edge_attrs.items():
        lines.append(f'  <key id="e_{name}" for="edge" attr.name="{name}" attr.type="{typ}"/>')
    lines.append('  <graph id="instagram" edgedefault="directed">')

    def node(node_id, **attrs):
        data = "".join(f'<data key="{k}">{escape(str(v))}</data>' for k, v in attrs.items() if v is not None)
        lines.append(f"    <node id={quoteattr(node_id)}>{data}</node>")

    for user_id, username, follower_count in conn.execute("SELECT user_id, username, follower_count FROM users"):
        node(f"u:{p(user_id)}", type="user", label=("u_" + p(username)) if pseudo and username else username,
             follower_count=follower_count)
    for media_pk, code, kind, likes, comments in conn.execute(
            "SELECT media_pk, code, kind, like_count, comment_count FROM media"):
        node(f"m:{media_pk}", type="media", label=code, kind=kind, like_count=likes, comment_count=comments)

    edge_queries = [
        ("follows", "SELECT 'u:'||follower_id, 'u:'||followee_id, 1 FROM follows", True, True),
        ("likes", "SELECT 'u:'||user_id, 'm:'||media_pk, 1 FROM likes", True, False),
        ("comments", "SELECT 'u:'||user_id, 'm:'||media_pk, COUNT(*) FROM comments GROUP BY 1, 2", True, False),
        ("reposts", "SELECT 'u:'||user_id, 'm:'||media_pk, 1 FROM reposts", True, False),
        ("authored", "SELECT 'u:'||user_id, 'm:'||media_pk, 1 FROM media_authors", True, False),
        ("tagged", "SELECT 'm:'||media_pk, 'u:'||user_id, 1 FROM media_tags", False, True),
        ("related", "SELECT 'u:'||user_id, 'u:'||related_user_id, 1 FROM related_accounts", True, True),
    ]
    known = {line.split('"')[1] for line in lines if line.startswith("    <node")}

    def ref(value: str, is_user: bool) -> str:
        return f"u:{p(value[2:])}" if is_user else value

    for relation, sql, src_user, dst_user in edge_queries:
        for src, dst, weight in conn.execute(sql):
            src, dst = ref(src, src_user), ref(dst, dst_user)
            if src not in known or dst not in known:
                continue
            lines.append(f"    <edge source={quoteattr(src)} target={quoteattr(dst)}>"
                         f'<data key="e_relation">{relation}</data><data key="e_weight">{weight}</data></edge>')
    lines += ["  </graph>", "</graphml>"]
    path = out / "instagram.graphml"
    path.write_text("\n".join(lines), encoding="utf-8")
    return [path]


EXPORTERS = {"csv": export_csv, "parquet": export_parquet, "graphml": export_graphml}


def run(paths: Paths, fmt: str, pseudonymize: bool = False, out_dir: Path | None = None) -> list[Path]:
    out = out_dir or paths.export / fmt
    out.mkdir(parents=True, exist_ok=True)
    conn = connect(paths.dataset_db)
    pseudo = Pseudonymizer() if pseudonymize else None
    written = EXPORTERS[fmt](conn, out, pseudo)
    conn.close()
    log.info("Exported %d file(s) to %s%s", len(written), out, " (pseudonymized)" if pseudo else "")
    return written
